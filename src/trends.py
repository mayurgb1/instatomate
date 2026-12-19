"""Workflow "trends": Trend Radar.

Finds trending reels in your niche with the official Instagram Graph API
(hashtag search + business discovery), ranks them, auto-discovers new hashtags,
and sends a report to Telegram. Results are saved to trends.json and used to
pick hashtags for your own captions.

Analysis only: it never downloads or reposts other creators' videos.

Usage: python -m src.trends
"""
from __future__ import annotations

import json
import logging
import os
import re
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .config import Config, load_config
from .log import setup_logging
from .telegram import TelegramClient, esc

log = logging.getLogger("trends")
HASHTAG_RE = re.compile(r"#(\w+)", re.UNICODE)
MENTION_RE = re.compile(r"(?<![\w.])@([A-Za-z0-9._]{2,30})")
TRENDS_FILE = "trends.json"


def extract_mentions(caption: str | None) -> list[str]:
    return [m.lower().rstrip(".") for m in MENTION_RE.findall(caption or "")]


# ------------------------------------------------------------------ pure logic
def extract_hashtags(caption: str | None) -> list[str]:
    return [h.lower() for h in HASHTAG_RE.findall(caption or "") if not h.isdigit() and len(h) > 1]


def parse_ts(ts: str) -> datetime:
    # Graph API format: 2026-12-19T10:20:30+0000
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%S%z")


def is_reel(m: dict) -> bool:
    return m.get("media_product_type") == "REELS" or m.get("media_type") == "VIDEO"


def score(m: dict, now: datetime, followers: int | None = None) -> float:
    """Engagement velocity: weighted engagement per hour of age (newer + hotter = higher).
    For competitor posts, normalised by follower count so small accounts can win."""
    likes = m.get("like_count") or 0
    comments = m.get("comments_count") or 0
    try:
        age_h = max((now - parse_ts(m["timestamp"])).total_seconds() / 3600, 0)
    except (KeyError, ValueError):
        age_h = 72
    s = (likes + 3 * comments) / (age_h + 2) ** 1.2
    if followers:
        s = s / max(followers, 1000) * 10_000
    return round(s, 3)


def hook(caption: str | None, n: int = 90) -> str:
    first = (caption or "").strip().splitlines()[0] if (caption or "").strip() else ""
    first = HASHTAG_RE.sub("", first).strip()
    return first[:n] + ("…" if len(first) > n else "")


def pick_hashtags(seeds: list[str], discovered: list[str], log_: dict[str, str],
                  now: datetime, per_run: int, budget: int) -> list[str]:
    """Respect Instagram's limit of `budget` unique hashtags per rolling 7 days.
    Re-querying a hashtag already used this week is free."""
    week_ago = now - timedelta(days=7)
    used = {t for t, ts in log_.items() if datetime.fromisoformat(ts) >= week_ago}
    picked: list[str] = []
    seen: set[str] = set()
    remaining = budget - len(used)
    for t in [s.lower().lstrip("#") for s in seeds] + discovered:
        if t in seen or len(picked) >= per_run:
            continue
        seen.add(t)
        if t in used:
            picked.append(t)
        elif remaining > 0:
            picked.append(t)
            remaining -= 1
    return picked


def analyse(items: list[dict], tz: str, exclude: set[str], top_n: int) -> dict:
    items = sorted(items, key=lambda x: x["score"], reverse=True)
    top = items[:top_n]
    tag_counts: Counter = Counter()
    hours: Counter = Counter()
    for it in items[: max(top_n * 3, 30)]:
        tag_counts.update(set(extract_hashtags(it.get("caption"))))
        try:
            hours[parse_ts(it["timestamp"]).astimezone(ZoneInfo(tz)).hour] += 1
        except (KeyError, ValueError):
            pass
    trending_tags = [t for t, _ in tag_counts.most_common(40)]
    discovered = [t for t in trending_tags if t not in exclude][:15]
    lengths = [len(it.get("caption") or "") for it in top]
    return {
        "top": top,
        "trending_hashtags": trending_tags[:20],
        "discovered_hashtags": discovered,
        "best_hours": [h for h, _ in hours.most_common(4)],
        "avg_caption_len": int(sum(lengths) / len(lengths)) if lengths else 0,
    }


def suggested_hashtags(result: dict, seeds: list[str], n: int = 12) -> list[str]:
    out: list[str] = []
    for t in result.get("trending_hashtags", []) + [s.lower().lstrip("#") for s in seeds]:
        if t not in out:
            out.append(t)
    return out[:n]


def format_report(result: dict, queried: list[str], suggested: list[str], now_local: datetime) -> str:
    lines = [f"🔥 <b>Trend Radar</b> – {now_local:%d %b %Y}",
             f"Scanned: {', '.join(esc(t) if t.startswith('@') else '#' + esc(t) for t in queried) or '—'}", ""]
    if not result["top"]:
        lines.append("No reels found this run.")
    for i, it in enumerate(result["top"], 1):
        src = f"@{esc(it['source'][1:])}" if it["source"].startswith("@") else f"#{esc(it['source'])}"
        lines.append(f"{i}. ⚡{it['score']:.1f}  ❤️{it.get('like_count') or '?'} 💬{it.get('comments_count') or 0}"
                     f"  ({src})\n   {esc(hook(it.get('caption'))) or '<i>no caption</i>'}\n   {it.get('permalink', '')}")
    if result["trending_hashtags"]:
        lines += ["", "<b>Trending hashtags:</b> " + " ".join("#" + esc(t) for t in result["trending_hashtags"][:15])]
    if result["best_hours"]:
        lines.append("<b>Hot posting hours:</b> " + ", ".join(f"{h:02d}:00" for h in result["best_hours"]))
    lines.append(f"<b>Avg caption length (top):</b> {result['avg_caption_len']} chars")
    lines += ["", "<b>Suggested hashtags for your next reel:</b>", " ".join("#" + esc(t) for t in suggested)]
    lines += ["", "<i>Use these as inspiration for ORIGINAL reels – reposting others' videos hurts reach.</i>"]
    return "\n".join(lines)


# ------------------------------------------------------------------ IO
def load_trends(path: str = TRENDS_FILE) -> dict:
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            txt = f.read().strip()
            if txt:
                return json.loads(txt)
    return {}


def save_trends(data: dict, path: str = TRENDS_FILE) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


def run_trends(cfg: Config, ig, tg, now: datetime, data: dict) -> dict:
    tcfg = cfg.trends
    seeds = tcfg.get("seed_hashtags", [])
    log_ = data.setdefault("hashtag_log", {})
    items: dict[str, dict] = {}
    errors: list[str] = []
    notes: list[str] = []

    blocked_until = data.get("hashtag_blocked_until")
    hashtags_blocked = bool(blocked_until and datetime.fromisoformat(blocked_until) > now)
    queried = [] if hashtags_blocked else pick_hashtags(
        seeds, data.get("discovered_hashtags", []), log_, now,
        int(tcfg.get("per_run", 6)), int(tcfg.get("weekly_hashtag_budget", 30)))
    if hashtags_blocked:
        notes.append("Hashtag search paused (needs Meta App Review) – using competitor radar.")

    for tag in queried:
        try:
            hid = ig.hashtag_id(tag)
            log_[tag] = now.isoformat()
            if not hid:
                continue
            for edge in ("top_media", "recent_media"):
                for m in ig.hashtag_media(hid, edge):
                    if is_reel(m) and m["id"] not in items:
                        items[m["id"]] = {**m, "source": tag, "score": score(m, now)}
        except Exception as exc:  # noqa: BLE001
            msg = str(exc)
            if "Public Content Access" in msg or "must be reviewed" in msg:
                data["hashtag_blocked_until"] = (now + timedelta(days=7)).isoformat()
                notes.append("Hashtag search needs Meta App Review for <b>Instagram Public Content Access</b> "
                             "(free). Paused for 7 days; competitor radar keeps running.")
                queried = []
                break
            log.warning("hashtag #%s failed: %s", tag, exc)
            errors.append(f"#{tag}: {exc}")

    # ---- competitor radar with automatic snowball discovery ----
    bad = set(data.get("bad_competitors", []))
    stats: dict = data.setdefault("competitor_stats", {})
    configured = [u.lower().lstrip("@") for u in (tcfg.get("competitors") or [])]
    discovered = [u for u in data.get("discovered_competitors", []) if u not in bad]
    # best-performing known accounts first, then fresh discoveries
    ranked_known = sorted(stats, key=lambda u: stats[u].get("avg_score", 0), reverse=True)
    order: list[str] = []
    for u in configured + ranked_known + discovered:
        if u not in order and u not in bad and u != (tcfg.get("own_username") or "").lower():
            order.append(u)
    max_acc = int(tcfg.get("max_competitors_per_run", 12))
    mention_counts: Counter = Counter()
    scanned: list[str] = []
    for user in order[:max_acc]:
        try:
            bd = ig.business_discovery(user)
        except Exception as exc:  # noqa: BLE001
            msg = str(exc)
            if "code=110" in msg or "Invalid user" in msg or "Cannot find" in msg or "code=100" in msg:
                bad.add(user)  # personal account / doesn't exist – never retry
            else:
                errors.append(f"@{user}: {msg[:120]}")
            continue
        scanned.append(user)
        followers = bd.get("followers_count")
        scores = []
        for m in (bd.get("media") or {}).get("data", []):
            mention_counts.update(set(extract_mentions(m.get("caption"))))
            if is_reel(m) and m["id"] not in items:
                s = score(m, now, followers)
                scores.append(s)
                items[m["id"]] = {**m, "source": f"@{user}", "followers": followers, "score": s}
        stats[user] = {"followers": followers, "avg_score": round(sum(scores) / len(scores), 3) if scores else 0,
                       "checked_at": now.isoformat(timespec="seconds")}

    known = set(order) | bad
    new_accounts = [u for u, _ in mention_counts.most_common() if u not in known]
    data["discovered_competitors"] = (discovered + new_accounts)[:100]
    data["bad_competitors"] = sorted(bad)[:500]
    if new_accounts:
        notes.append("New accounts discovered: " + " ".join("@" + esc(u) for u in new_accounts[:8]))

    exclude = {s.lower().lstrip("#") for s in seeds} | set(queried)
    result = analyse(list(items.values()), cfg.timezone, exclude, int(tcfg.get("top_n", 10)))
    sugg = suggested_hashtags(result, seeds)
    data.update({
        "updated_at": now.isoformat(timespec="seconds"),
        "queried": queried,
        "top": result["top"],
        "trending_hashtags": result["trending_hashtags"],
        "discovered_hashtags": result["discovered_hashtags"] or data.get("discovered_hashtags", []),
        "best_hours": result["best_hours"],
        "suggested_hashtags": sugg,
    })
    # prune hashtag log older than 8 days
    cutoff = now - timedelta(days=8)
    data["hashtag_log"] = {t: ts for t, ts in log_.items() if datetime.fromisoformat(ts) >= cutoff}

    report = format_report(result, queried + ["@" + u for u in scanned], sugg,
                           now.astimezone(ZoneInfo(cfg.timezone)))
    if notes:
        report += "\n\n" + "\n".join("ℹ️ " + n for n in notes)
    if errors:
        report += "\n\n⚠️ " + esc("; ".join(errors)[:800])
    tg.send_message(cfg.telegram_user_id, report)
    log.info("trend radar: %d reels ranked (%d hashtags, %d accounts), %d errors",
             len(items), len(queried), len(scanned), len(errors))
    return data


def main() -> int:
    setup_logging()
    cfg = load_config()
    cfg.require("telegram_token", "telegram_user_id")
    if not cfg.trends.get("enabled", True):
        log.info("trends disabled in config.yaml")
        return 0
    from .instagram import InstagramClient
    page = cfg.pages[cfg.trends.get("page", next(iter(cfg.pages)))]
    page.require("ig_id", "token")
    ig = InstagramClient(page.ig_id, page.token, cfg.graph_version, host=cfg.graph_host)
    tg = TelegramClient(cfg.telegram_token)
    data = load_trends()
    data = run_trends(cfg, ig, tg, datetime.now(timezone.utc), data)
    save_trends(data)
    return 0


if __name__ == "__main__":
    sys.exit(main())
