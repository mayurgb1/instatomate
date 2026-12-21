"""Workflow "trends": AI-Enhanced Trend Radar.

Finds trending reels in your niche with the official Instagram Graph API
(business discovery + hashtag search), ranks them by engagement velocity,
comment-debate ratio, and breakout outlier score, filters out spam tags,
and (when GEMINI_API_KEY is set) generates a daily AI Viral Playbook +
discovers fresh rising accounts via Google Search grounding.

Results are saved to trends.json and automatically feed live winning hooks,
SEO keywords, and clean niche hashtags into src/caption.py.

Analysis only: never downloads or reposts other creators' videos.

Usage: python -m src.trends
"""
from __future__ import annotations

import json
import logging
import os
import re
import statistics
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

# Pure junk/bot tags to exclude (keeps high-reach animation/story discovery tags)
SPAM_TAGS = {
    "follow", "followme", "followforfollow", "f4f", "like", "likeforlike", "l4l",
    "share", "comment", "claudecode", "codedshorts", "video", "videos", "insta",
}


# ------------------------------------------------------------------ pure logic
def extract_hashtags(caption: str | None) -> list[str]:
    return [h.lower() for h in HASHTAG_RE.findall(caption or "")
            if not h.isdigit() and len(h) > 1 and h.lower() not in SPAM_TAGS]


def extract_mentions(caption: str | None) -> list[str]:
    return [m.lower().rstrip(".") for m in MENTION_RE.findall(caption or "")]


def parse_ts(ts: str) -> datetime:
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%S%z")


def is_reel(m: dict) -> bool:
    return m.get("media_product_type") == "REELS" or m.get("media_type") == "VIDEO"


def debate_rate(m: dict) -> float:
    """Comments per 100 likes – high debate rate signals A/B & controversy winners."""
    likes = max(m.get("like_count") or 0, 1)
    comments = m.get("comments_count") or 0
    return round((comments / likes) * 100.0, 2)


def score(m: dict, now: datetime, followers: int | None = None) -> float:
    """Engagement velocity weighted heavily toward comments (debate/community signal),
    normalised by account size, with a hot-now boost for reels under 48h / 7d old."""
    likes = m.get("like_count") or 0
    comments = m.get("comments_count") or 0
    try:
        age_h = max((now - parse_ts(m["timestamp"])).total_seconds() / 3600, 0)
    except (KeyError, ValueError):
        age_h = 72
    s = (likes + 4 * comments) / (age_h + 2) ** 1.2
    if age_h <= 48:
        s *= 1.4
    elif age_h <= 168:
        s *= 1.15
    if followers:
        s = s / max(followers, 1000) * 10_000
    return round(s, 3)


def apply_breakout_multipliers(items: list[dict]) -> list[dict]:
    """Tag each reel with its breakout_x = score / account's median score and debate_pct.
    Breakout reels (2x-10x above a creator's baseline) reveal truly viral hooks."""
    by_src: dict[str, list[float]] = {}
    for it in items:
        by_src.setdefault(it.get("source", ""), []).append(float(it.get("score", 0)))
    medians = {src: max(statistics.median(vals), 0.01) for src, vals in by_src.items() if vals}
    for it in items:
        med = medians.get(it.get("source", ""), 1.0)
        bx = round(float(it.get("score", 0)) / med, 2)
        it["breakout_x"] = bx
        it["debate_pct"] = debate_rate(it)
        it["rank_score"] = round(float(it.get("score", 0)) * min(2.5, max(1.0, bx ** 0.35)), 3)
    return items


def hook(caption: str | None, n: int = 90) -> str:
    first = (caption or "").strip().splitlines()[0] if (caption or "").strip() else ""
    first = HASHTAG_RE.sub("", first).strip()
    return first[:n] + ("…" if len(first) > n else "")


def pick_hashtags(seeds: list[str], discovered: list[str], log_: dict[str, str],
                  now: datetime, per_run: int, budget: int) -> list[str]:
    """Respect Instagram's limit of `budget` unique hashtags per rolling 7 days."""
    week_ago = now - timedelta(days=7)
    used = {t for t, ts in log_.items() if datetime.fromisoformat(ts) >= week_ago}
    picked: list[str] = []
    seen: set[str] = set()
    remaining = budget - len(used)
    for t in [s.lower().lstrip("#") for s in seeds] + discovered:
        if t in seen or t in SPAM_TAGS or len(picked) >= per_run:
            continue
        seen.add(t)
        if t in used:
            picked.append(t)
        elif remaining > 0:
            picked.append(t)
            remaining -= 1
    return picked


def analyse(items: list[dict], tz: str, exclude: set[str], top_n: int,
            seen_ids: set[str] | None = None, max_per_account: int = 2,
            now: datetime | None = None, max_age_days: int = 30) -> dict:
    apply_breakout_multipliers(items)
    ranked = sorted(items, key=lambda x: x.get("rank_score", x["score"]), reverse=True)

    # Filter out reels already surfaced in previous Trend Radar runs!
    seen = seen_ids or set()
    unseen = [it for it in ranked if it.get("id") not in seen]

    # Prefer fresh reels (<= max_age_days) first, then fall back to older unseen hits
    if now is not None and max_age_days > 0:
        cutoff = now - timedelta(days=max_age_days)
        fresh, older = [], []
        for it in unseen:
            try:
                (fresh if parse_ts(it["timestamp"]) >= cutoff else older).append(it)
            except (KeyError, ValueError):
                older.append(it)
        ordered = fresh + older
    else:
        ordered = unseen

    # Enforce per-account diversity so one creator never hogs all 10 slots
    top: list[dict] = []
    per_src: Counter = Counter()
    overflow: list[dict] = []
    for it in ordered:
        src = it.get("source", "")
        if max_per_account > 0 and per_src[src] >= max_per_account:
            overflow.append(it)
            continue
        top.append(it)
        per_src[src] += 1
        if len(top) >= top_n:
            break
    # Top up from overflow only if we still have fewer than top_n unseen reels
    for it in overflow:
        if len(top) >= top_n:
            break
        top.append(it)

    tag_counts: Counter = Counter()
    tag_sources: dict[str, set] = {}
    hours: Counter = Counter()
    for it in ranked[: max(top_n * 8, 80)]:
        tags = set(extract_hashtags(it.get("caption")))
        tag_counts.update(tags)
        for t in tags:
            tag_sources.setdefault(t, set()).add(it.get("source", ""))
        try:
            hours[parse_ts(it["timestamp"]).astimezone(ZoneInfo(tz)).hour] += 1
        except (KeyError, ValueError):
            pass
    accounts = {s.lstrip("@").replace(".", "").replace("_", "")
                for s in {it.get("source", "") for it in items}}
    multi_source = len({it.get("source") for it in items}) > 1
    trending_tags = [t for t, _ in tag_counts.most_common(80)
                     if t not in accounts and (not multi_source or len(tag_sources.get(t, ())) >= 2)]
    # Add high-frequency single-source tags after cross-account ones so we always have a rich pool
    for t, _ in tag_counts.most_common(60):
        if t not in accounts and t not in trending_tags:
            trending_tags.append(t)
    discovered = [t for t in trending_tags if t not in exclude][:20]
    lengths = [len(it.get("caption") or "") for it in top]
    top_hooks = [hook(it.get("caption"), 110) for it in top if hook(it.get("caption"))]
    return {
        "top": top,
        "unseen_remaining": max(0, len(unseen) - len(top)),
        "top_hooks": top_hooks[:10],
        "trending_hashtags": trending_tags[:30],
        "discovered_hashtags": discovered,
        "best_hours": [h for h, _ in hours.most_common(4)],
        "avg_caption_len": int(sum(lengths) / len(lengths)) if lengths else 0,
    }


def suggested_hashtags(result: dict, seeds: list[str], n: int = 18) -> list[str]:
    out: list[str] = []
    for t in result.get("trending_hashtags", []) + [s.lower().lstrip("#") for s in seeds]:
        if t not in out and t not in SPAM_TAGS:
            out.append(t)
    return out[:n]


def format_report(result: dict, queried: list[str], suggested: list[str], now_local: datetime,
                  playbook: dict | None = None) -> str:
    lines = [f"🔥 <b>Trend Radar</b> – {now_local:%d %b %Y} (100% fresh unseen reels)",
             f"Scanned: {len(queried)} sources | Pool remaining: {result.get('unseen_remaining', 0)} unseen reels", ""]
    if not result["top"]:
        lines.append("No new unseen reels found this run.")
    for i, it in enumerate(result["top"][:10], 1):
        src = f"@{esc(it['source'][1:])}" if it["source"].startswith("@") else f"#{esc(it['source'])}"
        bx = it.get("breakout_x", 1.0)
        bx_txt = f" 🚀{bx:.1f}x" if bx >= 2.0 else ""
        deb = it.get("debate_pct", 0.0)
        deb_txt = f" 🔥{deb:.1f}%cmt" if deb >= 3.0 else ""
        lines.append(
            f"{i}. ⚡{it['score']:.1f}{bx_txt}{deb_txt}  ❤️{it.get('like_count') or '?'} 💬{it.get('comments_count') or 0}"
            f"  ({src})\n   {esc(hook(it.get('caption'))) or '<i>no caption</i>'}\n   {it.get('permalink', '')}"
        )

    if playbook:
        lines.append("")
        if playbook.get("why_trending"):
            lines.append(f"🧠 <b>Why #1 is winning:</b> {esc(playbook['why_trending'])}")
        if playbook.get("hook_templates"):
            lines.append("<b>Hook formulas to use today:</b>")
            for h in playbook["hook_templates"][:3]:
                lines.append(f"  • {esc(h)}")
        if playbook.get("seo_keywords"):
            lines.append("<b>SEO keywords:</b> " + ", ".join(esc(k) for k in playbook["seo_keywords"][:8]))

    if result["best_hours"]:
        lines += ["", "<b>Hot posting hours (IST):</b> " + ", ".join(f"{h:02d}:00" for h in result["best_hours"])]
    lines += ["", f"<b>Trending Hashtags ({len(suggested[:15])} high-reach tags):</b>",
              " ".join("#" + esc(t.lstrip("#")) for t in suggested[:15])]
    return "\n".join(lines)


# ------------------------------------------------------------------ AI Intelligence (Gemini Free Tier)
def _gemini_text(api_key: str, prompt: str, model: str = "gemini-3.5-flash-lite",
                 use_search: bool = True, session=None, timeout: int = 90) -> str:
    """Call Gemini free tier cleanly; auto-falls back to non-grounded mode if search returns 429."""
    import requests
    s = session or requests.Session()
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    headers = {"x-goog-api-key": api_key}
    body: dict = {"contents": [{"parts": [{"text": prompt}]}]}
    if use_search:
        body["tools"] = [{"google_search": {}}]
    r = s.post(url, headers=headers, json=body, timeout=timeout)
    if use_search and r.status_code in (400, 403, 429):
        log.info("Gemini search grounding unavailable (HTTP %d), retrying standard generation", r.status_code)
        body.pop("tools", None)
        r = s.post(url, headers=headers, json=body, timeout=timeout)
    if r.status_code >= 400:
        raise RuntimeError(f"Gemini HTTP {r.status_code}: {r.text[:240]}")
    parts = r.json().get("candidates", [{}])[0].get("content", {}).get("parts", [])
    return "\n".join(p["text"] for p in parts if "text" in p and not p.get("thought")).strip()


def discover_accounts_with_gemini(api_key: str, niche: str, known: set[str],
                                  model: str = "gemini-3.5-flash-lite", session=None) -> list[str]:
    """Ask Gemini for trending Instagram animation accounts. Returns candidate usernames;
    each is verified via business_discovery."""
    prompt = (
        f"List 25 popular, active Instagram Reels accounts in this niche: {niche}. "
        "Focus on interactive story/what-would-you-do/horror/POV/stickman/3D short animation pages getting high engagement. "
        f"Exclude these: {', '.join(sorted(known)[:80])}. "
        "Reply ONLY with Instagram usernames, one per line, without @ or any other text."
    )
    text = _gemini_text(api_key, prompt, model=model, use_search=True, session=session, timeout=120)
    out = []
    for line in text.splitlines():
        u = line.strip().lstrip("-*•0123456789. ").lstrip("@").strip().lower()
        if re.fullmatch(r"[a-z0-9._]{2,30}", u) and u not in known and u not in out:
            out.append(u)
    return out[:25]


def build_viral_playbook(api_key: str, top: list[dict], niche: str,
                         model: str = "gemini-3.5-flash-lite", session=None) -> dict:
    """Use Gemini to deconstruct today's top breakout reels into actionable hook formulas,
    Instagram Search SEO keywords, and top 5 clean hashtags."""
    if not api_key or not top:
        return {}
    summary = "\n".join(
        f"- {it.get('source')} | likes={it.get('like_count')} comments={it.get('comments_count')} "
        f"breakout={it.get('breakout_x', 1)}x debate={it.get('debate_pct', 0)}% | "
        f"caption: {(it.get('caption') or '')[:180].replace(chr(10), ' ')}"
        for it in top[:10]
    )
    prompt = (
        f"You are an Instagram Reels growth strategist for the niche: {niche}.\n"
        "Analyze today's top-performing Reels below:\n"
        f"{summary}\n\n"
        "Return ONLY valid JSON (no markdown fences) with these keys:\n"
        '  "why_trending": one crisp sentence explaining the psychological hook driving #1,\n'
        '  "hook_templates": array of 3 short fill-in-the-blank opening hook formulas (<90 chars each),\n'
        '  "seo_keywords": array of 6-8 natural Instagram Search phrases people search in this niche,\n'
        '  "best_hashtags": array of 12-15 high-reach trending hashtags WITHOUT # (mix of 5 hyper-specific niche tags, 5 mid-volume topic tags, and 4 broad animation/story discovery tags).\n'
    )
    raw = _gemini_text(api_key, prompt, model=model, use_search=True, session=session, timeout=90)
    m = re.search(r"\{.*\}", raw, re.DOTALL)
    if not m:
        return {}
    parsed = json.loads(m.group(0))
    if isinstance(parsed.get("best_hashtags"), list):
        parsed["best_hashtags"] = [
            re.sub(r"[^a-z0-9_]", "", str(t).lower().lstrip("#"))
            for t in parsed["best_hashtags"]
            if str(t).lower().lstrip("#") not in SPAM_TAGS
        ][:15]
        parsed["best_hashtags"] = [t for t in parsed["best_hashtags"] if t]
    return parsed


# ------------------------------------------------------------------ IO
def append_links_file(path: str, reels: list[dict]) -> int:
    """Append each reel's Instagram permalink to `path` (one URL per line, deduplicated)."""
    if not path:
        return 0
    existing: set[str] = set()
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            existing = {ln.strip().split("?")[0].rstrip("/") for ln in f if ln.strip()}
    new = []
    for it in reels:
        url = (it.get("permalink") or "").strip()
        if not url or "instagram.com/" not in url:
            continue
        key = url.split("?")[0].rstrip("/")
        if key in existing:
            continue
        existing.add(key)
        new.append(url)
    if new:
        with open(path, "a", encoding="utf-8") as f:
            for url in new:
                f.write(url + "\n")
    return len(new)


def merge_today_favourites(data: dict, reels: list[dict], now_local: datetime) -> list[str]:
    """Keep only today's reel links (local day), merged across runs, ranked best-first.

    State lives in data["favourites"] = {"day": "YYYY-MM-DD", "scores": {url: rank_score}}.
    A new day starts a fresh list.
    """
    day = now_local.date().isoformat()
    fav = data.get("favourites") or {}
    if fav.get("day") != day:
        fav = {"day": day, "scores": {}}
    scores: dict[str, float] = fav.setdefault("scores", {})
    for it in reels:
        url = (it.get("permalink") or "").strip()
        if "instagram.com/" not in url:
            continue
        key = url.split("?")[0].rstrip("/") + "/"
        s = float(it.get("rank_score", it.get("score", 0)) or 0)
        if s > scores.get(key, -1.0):
            scores[key] = round(s, 3)
    data["favourites"] = fav
    return [u for u, _ in sorted(scores.items(), key=lambda kv: kv[1], reverse=True)]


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

    # ---- competitor radar with automatic snowball + weekly AI web discovery ----
    bad = set(data.get("bad_competitors", []))
    stats: dict = data.setdefault("competitor_stats", {})
    configured = [u.lower().lstrip("@") for u in (tcfg.get("competitors") or [])]
    discovered = [u for u in data.get("discovered_competitors", []) if u not in bad]

    last_ai = data.get("ai_discovery_at")
    if cfg.gemini_api_key and (not last_ai or now - datetime.fromisoformat(last_ai) > timedelta(days=3)):
        try:
            known = set(configured) | set(discovered) | bad | set(stats)
            found = discover_accounts_with_gemini(
                cfg.gemini_api_key, tcfg.get("niche", "animation"), known, cfg.caption_model)
            discovered = discovered + found
            data["ai_discovery_at"] = now.isoformat()
            if found:
                notes.append(f"🤖 AI web search suggested {len(found)} new accounts to verify.")
        except Exception as exc:  # noqa: BLE001
            log.warning("AI account discovery failed: %s", exc)

    ranked_known = sorted(stats, key=lambda u: stats[u].get("avg_score", 0), reverse=True)
    max_acc = int(tcfg.get("max_competitors_per_run", 12))
    explore = max(2, max_acc // 3)
    fresh = [u for u in discovered if u not in stats]
    order: list[str] = []
    own = (tcfg.get("own_username") or "").lower()
    for u in configured + ranked_known[: max_acc - explore] + fresh[:explore] + ranked_known + fresh:
        if u not in order and u not in bad and u != own:
            order.append(u)

    mention_counts: Counter = Counter()
    scanned: list[str] = []
    for user in order[:max_acc]:
        try:
            bd = ig.business_discovery(user)
        except Exception as exc:  # noqa: BLE001
            msg = str(exc)
            if "code=110" in msg or "Invalid user" in msg or "Cannot find" in msg or "code=100" in msg:
                bad.add(user)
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
        stats[user] = {
            "followers": followers,
            "avg_score": round(sum(scores) / len(scores), 3) if scores else 0,
            "checked_at": now.isoformat(timespec="seconds"),
        }

    known = set(order) | bad
    new_accounts = [u for u, _ in mention_counts.most_common() if u not in known]
    data["discovered_competitors"] = (discovered + new_accounts)[:100]
    data["bad_competitors"] = sorted(bad)[:500]
    if new_accounts:
        notes.append("New accounts discovered: " + " ".join("@" + esc(u) for u in new_accounts[:8]))

    # Prune old seen_reel_ids (>30 days) so previously shown reels are never duplicated
    seen_map: dict[str, str] = data.get("seen_reel_ids") or {}
    seen_ttl = int(tcfg.get("seen_ttl_days", 30))
    seen_cutoff = now - timedelta(days=seen_ttl)
    seen_map = {rid: ts for rid, ts in seen_map.items() if datetime.fromisoformat(ts) >= seen_cutoff}

    exclude = {s.lower().lstrip("#") for s in seeds} | set(queried)
    result = analyse(
        list(items.values()), cfg.timezone, exclude, int(tcfg.get("top_n", 10)),
        seen_ids=set(seen_map),
        max_per_account=int(tcfg.get("max_per_account", 2)),
        now=now,
        max_age_days=int(tcfg.get("max_age_days", 30)),
    )
    # Mark newly shown top reels as seen so the next run picks brand-new viral reels
    for it in result["top"]:
        if it.get("id"):
            seen_map[it["id"]] = now.isoformat(timespec="seconds")
    links_path = tcfg.get("links_file", "links.txt")
    added = 0
    try:
        added = append_links_file(links_path, result["top"])
        log.info("saved %d new reel link(s) to %s", added, links_path)
    except OSError as exc:
        log.warning("could not write links file: %s", exc)

    try:
        drive_name = (tcfg.get("drive_links_file") or "").strip()
        file_id = os.environ.get("LINKS_FILE_ID", "").strip()
        drive = None
        if (drive_name or file_id) and cfg.google_sa_info:
            from .drive import DriveClient
            drive = DriveClient(cfg.google_sa_info)
            if not file_id:
                file_id = drive.find_file(drive_name)
            # File emptied (links used up) -> start a fresh ranked list, don't re-add old ones
            if file_id and not drive.read_text(file_id).strip():
                data.pop("favourites", None)
        ranked_links = merge_today_favourites(data, result["top"], now.astimezone(ZoneInfo(cfg.timezone)))
        if drive and ranked_links:
            if file_id:
                drive.write_text(file_id, "\n".join(ranked_links) + "\n")
                log.info("wrote %d ranked link(s) for today to Drive file '%s'",
                         len(ranked_links), drive_name or file_id)
            else:
                notes.append(f"Could not find Drive file '{esc(drive_name)}' – share it with the bot's "
                             "service account (or put it inside the reels folder).")
    except Exception as exc:  # noqa: BLE001
        log.warning("could not append links to Drive file: %s", exc)

    sugg = suggested_hashtags(result, seeds, n=18)

    # AI Viral Playbook (optional — runs automatically when GEMINI_API_KEY is set)
    playbook = data.get("ai_playbook") or {}
    if cfg.gemini_api_key and result["top"]:
        try:
            pb = build_viral_playbook(cfg.gemini_api_key, result["top"],
                                      tcfg.get("niche", "animation"), cfg.caption_model)
            if pb:
                playbook = pb
                log.info("AI viral playbook generated (%d hook formulas, %d SEO keywords)",
                         len(pb.get("hook_templates", [])), len(pb.get("seo_keywords", [])))
        except Exception as exc:  # noqa: BLE001
            log.warning("AI viral playbook failed: %s", exc)

    merged_tags = []
    for t in (playbook.get("best_hashtags") or []) + sugg:
        t = t.lower().lstrip("#")
        if t and t not in SPAM_TAGS and t not in merged_tags:
            merged_tags.append(t)

    data.update({
        "updated_at": now.isoformat(timespec="seconds"),
        "queried": queried,
        "top": result["top"],
        "seen_reel_ids": seen_map,
        "unseen_remaining": result.get("unseen_remaining", 0),
        "top_hooks": result["top_hooks"],
        "trending_hashtags": result["trending_hashtags"],
        "discovered_hashtags": result["discovered_hashtags"] or data.get("discovered_hashtags", []),
        "best_hours": result["best_hours"],
        "suggested_hashtags": merged_tags[:18],
        "ai_playbook": playbook,
    })
    cutoff = now - timedelta(days=8)
    data["hashtag_log"] = {t: ts for t, ts in log_.items() if datetime.fromisoformat(ts) >= cutoff}

    report = format_report(result, queried + ["@" + u for u in scanned], merged_tags,
                           now.astimezone(ZoneInfo(cfg.timezone)), playbook=playbook)
    if notes:
        report += "\n\n" + "\n".join("ℹ️ " + n for n in notes)
    if errors:
        report += "\n\n⚠️ " + esc("; ".join(errors)[:800])
    tg.send_message(cfg.telegram_user_id, report)
    log.info("trend radar: %d reels ranked (%d hashtags, %d accounts), %d errors",
             len(items), len(queried), len(scanned), len(errors))
    return data


def favourites_link_count(cfg: Config) -> int | None:
    """Number of reel links currently in the Drive favourites file (None if it can't be read)."""
    name = (cfg.trends.get("drive_links_file") or "").strip()
    file_id = os.environ.get("LINKS_FILE_ID", "").strip()
    if not (name or file_id) or not cfg.google_sa_info:
        return None
    try:
        from .drive import DriveClient
        drive = DriveClient(cfg.google_sa_info)
        file_id = file_id or drive.find_file(name)
        if not file_id:
            return None
        return sum(1 for ln in drive.read_text(file_id).splitlines() if "instagram.com/" in ln)
    except Exception as exc:  # noqa: BLE001
        log.warning("could not read favourites file: %s", exc)
        return None


def main() -> int:
    setup_logging()
    cfg = load_config()
    cfg.require("telegram_token", "telegram_user_id")
    if not cfg.trends.get("enabled", True):
        log.info("trends disabled in config.yaml")
        return 0
    data = load_trends()
    now_utc = datetime.now(timezone.utc)
    today_local = now_utc.astimezone(ZoneInfo(cfg.timezone)).date().isoformat()
    last_fav_day = (data.get("favourites") or {}).get("day")
    # Run when: forced (dashboard/manual), OR first run of a new day (daily 6 AM), OR file is empty.
    force = os.environ.get("TRENDS_FORCE", "").lower() in ("1", "true", "yes")
    if not force and last_fav_day == today_local:
        n = favourites_link_count(cfg)
        if n:
            log.info("Already ran today (%s) and Favourite Reels file still has %d link(s) – skipping Trend Radar",
                     today_local, n)
            return 0
    from .instagram import InstagramClient
    page = cfg.pages[cfg.trends.get("page", next(iter(cfg.pages)))]
    page.require("ig_id", "token")
    ig = InstagramClient(page.ig_id, page.token, cfg.graph_version, host=cfg.graph_host)
    tg = TelegramClient(cfg.telegram_token)
    data = run_trends(cfg, ig, tg, now_utc, data)
    save_trends(data)
    return 0


if __name__ == "__main__":
    sys.exit(main())
