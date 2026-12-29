"""Live Growth Meter persistence, metrics calculation, and Telegram report formatting."""
from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime, timezone

from .config import Config, PageConfig
from .state import State
from .telegram import esc

log = logging.getLogger("growth")

MILESTONES = [100, 500, 1000, 5000, 10000, 50000, 100000]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _fmt_compact(n: int) -> str:
    if n >= 1000 and n % 1000 == 0:
        return f"{n // 1000}K"
    if n >= 1000:
        return f"{n / 1000:.1f}K"
    return f"{n:,}"


def load_growth(path: str = "growth.json") -> dict:
    if not path or not os.path.exists(path):
        return {"updated_at": "", "pages": {}}
    with open(path, encoding="utf-8") as f:
        txt = f.read().strip()
    if not txt:
        return {"updated_at": "", "pages": {}}
    data = json.loads(txt)
    if not isinstance(data, dict):
        return {"updated_at": "", "pages": {}}
    data.setdefault("pages", {})
    return data


def save_growth(data: dict, path: str = "growth.json") -> None:
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".growth.", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, sort_keys=False, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


def milestone_meter(followers: int) -> dict:
    followers = max(0, int(followers or 0))
    target = MILESTONES[-1]
    for m in MILESTONES:
        if followers < m:
            target = m
            break
    pct = min(100, int(round((followers / max(target, 1)) * 100)))
    filled = max(0, min(10, int(round(pct / 10))))
    bar = ("█" * filled) + ("░" * (10 - filled))
    if followers < 500:
        stage = "🌱 Warm-Up"
    elif followers < 2500:
        stage = "📈 Rising"
    elif followers < 10000:
        stage = "🔥 Momentum"
    else:
        stage = "🚀 Viral"
    return {
        "target": target,
        "target_label": _fmt_compact(target),
        "pct": pct,
        "bar": bar,
        "stage": stage,
    }


def diagnose_growth(
    avg_watch_time_s: float,
    like_rate_pct: float,
    share_rate_pct: float,
    total_shares: int,
    total_views: int,
) -> dict:
    """Self-improving Growth Brain: turns live Meta metrics into concrete adaptive rules for the next Reel."""
    if total_views <= 0:
        return {
            "status": "collecting",
            "bottleneck": "Need first post insights",
            "next_action": "Publish 45-48s 3-Act mini-movie (20-22 shots, seamless BGM arc, zero in-video begging)",
            "target_words_min": 128,
            "target_words_max": 152,
            "target_duration_s": "45-48s",
            "anti_cliche_mystery": True,
            "bgm_enabled": True,
            "comment_cta_mode": "personal life question + caption-only DM share (zero in-video begging)",
        }

    low_watch = 0.0 < avg_watch_time_s < 20.0
    low_shares = total_shares == 0 or share_rate_pct < 0.8
    strong_likes = like_rate_pct >= 3.0

    if low_watch and low_shares:
        bottleneck = f"Avg watch {avg_watch_time_s:.1f}s + {total_shares} shares"
        next_action = "45-48s 3-Act mini-movie (20-22 shots @ ~2.2s, 3 gut-punches + miracle twist, <1% dead air, caption-only DM share)"
        w_min, w_max, dur_lbl = 128, 152, "45-48s"
    elif low_watch:
        bottleneck = f"Avg watch {avg_watch_time_s:.1f}s (mid-movie drop-off)"
        next_action = "45-48s 3-Act pacing: quirky 0-2s hook + 11s split crossroads + literal visual metaphor every ~2.2s"
        w_min, w_max, dur_lbl = 128, 152, "45-48s"
    elif low_shares:
        bottleneck = f"Low shares ({share_rate_pct:.2f}%)"
        next_action = "Cross-generational gratitude payoff + zero in-video begging + caption DM-share ('Yeh us ... ko bhejo') + 4-5 laser tags"
        w_min, w_max, dur_lbl = 130, 154, "45-49s"
    else:
        bottleneck = "None — scaling @shreyesbagall 46s 3-Act breakout formula"
        next_action = "Scale 45-50s 3-Act WomenInBlue & gratitude mini-movies (20-24 shots, seamless BGM arc, 4-5 laser tags)"
        w_min, w_max, dur_lbl = 130, 156, "45-50s"

    return {
        "status": "optimizing" if (low_watch or low_shares) else "scaling",
        "art_validated": strong_likes,
        "bottleneck": bottleneck,
        "next_action": next_action,
        "target_words_min": w_min,
        "target_words_max": w_max,
        "target_duration_s": dur_lbl,
        "max_hashtags": 5,
        "anti_cliche_mystery": True,
        "bgm_enabled": True,
        "comment_cta_mode": "personal life question + caption-only DM share + next-hero follow hook (4-5 hashtags, zero in-video begging)",
    }


def _extract_hook(caption: str) -> str:
    for ln in (caption or "").splitlines():
        s = ln.strip()
        if s and not s.startswith("#"):
            return s[:90]
    return ""


def collect_page_growth(
    page: PageConfig,
    ig,
    drive,
    state: State,
    day_str: str,
    quota: int,
    prev_data: dict | None = None,
    limit: int = 12,
) -> dict:
    prev_data = prev_data or {}
    history: list[dict] = list(prev_data.get("history") or [])
    prev_followers = int(prev_data.get("followers_count", 0)) if prev_data else None

    profile = {
        "id": page.ig_id,
        "username": prev_data.get("username", page.key),
        "followers_count": int(prev_data.get("followers_count", 0)),
        "follows_count": int(prev_data.get("follows_count", 0)),
        "media_count": int(prev_data.get("media_count", 0)),
    }
    if ig is not None and hasattr(ig, "profile_stats"):
        try:
            fetched = ig.profile_stats()
            if isinstance(fetched, dict):
                profile.update(fetched)
        except Exception as exc:  # noqa: BLE001
            log.warning("[%s] profile_stats failed (non-fatal): %s", page.key, exc)

    reels: list[dict] = []
    if ig is not None and hasattr(ig, "own_reel_insights"):
        try:
            reels = ig.own_reel_insights(limit=limit) or []
        except Exception as exc:  # noqa: BLE001
            log.warning("[%s] own_reel_insights failed (non-fatal): %s", page.key, exc)

    queue_remaining = int(prev_data.get("queue_remaining", 0))
    if drive is not None and page.folder_id and hasattr(drive, "list_videos"):
        try:
            known = state.known_ids(page.key)
            queue_remaining = sum(1 for f in drive.list_videos(page.folder_id) if f.get("id") not in known)
        except Exception as exc:  # noqa: BLE001
            log.warning("[%s] queue count failed (non-fatal): %s", page.key, exc)

    followers = int(profile.get("followers_count") or 0)
    media_count = int(profile.get("media_count") or 0)
    followers_delta = (followers - prev_followers) if prev_followers is not None else 0

    same_day_points = [h for h in history if h.get("day") == day_str]
    if same_day_points:
        followers_delta_today = followers - int(same_day_points[0].get("followers", followers))
    else:
        followers_delta_today = followers_delta

    total_views = sum(int(m.get("views") or 0) for m in reels)
    total_reach = sum(int(m.get("reach") or 0) for m in reels)
    total_likes = sum(int(m.get("like_count") or 0) for m in reels)
    total_comments = sum(int(m.get("comments_count") or 0) for m in reels)
    total_saves = sum(int(m.get("saved") or 0) for m in reels)
    total_shares = sum(int(m.get("shares") or 0) for m in reels)

    replay_vals = [float(m.get("replay_x") or 0.0) for m in reels if float(m.get("replay_x") or 0.0) > 0]
    avg_replay_x = round(sum(replay_vals) / len(replay_vals), 2) if replay_vals else 0.0
    watch_vals = [float(m.get("avg_watch_time_s") or 0.0) for m in reels if float(m.get("avg_watch_time_s") or 0.0) > 0]
    avg_watch_time_s = round(sum(watch_vals) / len(watch_vals), 2) if watch_vals else 0.0
    like_rate_pct = round((total_likes / total_reach) * 100.0, 2) if total_reach > 0 else 0.0
    share_rate_pct = round((total_shares / total_reach) * 100.0, 2) if total_reach > 0 else 0.0
    brain = diagnose_growth(avg_watch_time_s, like_rate_pct, share_rate_pct, total_shares, total_views)

    best_reel = None
    top_hooks: list[str] = []
    ranked_reels = sorted(
        reels,
        key=lambda m: (int(m.get("views") or 0), float(m.get("replay_x") or 0.0)),
        reverse=True,
    )
    if ranked_reels:
        b = ranked_reels[0]
        best_reel = {
            "id": str(b.get("id", "")),
            "hook": _extract_hook(b.get("caption", "")),
            "views": int(b.get("views") or 0),
            "reach": int(b.get("reach") or 0),
            "replay_x": float(b.get("replay_x") or 0.0),
            "shares": int(b.get("shares") or 0),
            "saves": int(b.get("saved") or 0),
            "permalink": str(b.get("permalink") or ""),
        }
        for m in ranked_reels:
            hk = _extract_hook(m.get("caption", ""))
            if hk and hk not in top_hooks:
                top_hooks.append(hk)
            if len(top_hooks) >= 3:
                break

    runway_days = round(queue_remaining / max(quota, 1), 1)
    meter = milestone_meter(followers)
    ts = _utc_now()

    point = {
        "ts": ts,
        "day": day_str,
        "followers": followers,
        "media_count": media_count,
        "views": total_views,
        "reach": total_reach,
        "avg_replay_x": avg_replay_x,
        "avg_watch_time_s": avg_watch_time_s,
        "saves": total_saves,
        "shares": total_shares,
        "queue_remaining": queue_remaining,
    }
    history.append(point)
    if len(history) > 90:
        history = history[-90:]

    return {
        "updated_at": ts,
        "page_name": page.name,
        "username": str(profile.get("username") or page.key),
        "followers_count": followers,
        "follows_count": int(profile.get("follows_count") or 0),
        "media_count": media_count,
        "followers_delta": followers_delta,
        "followers_delta_today": followers_delta_today,
        "posts_today": state.posts_today(page.key, day_str),
        "daily_quota": quota,
        "queue_remaining": queue_remaining,
        "runway_days": runway_days,
        "milestone": meter,
        "recent_reels_count": len(reels),
        "views": total_views,
        "reach": total_reach,
        "likes": total_likes,
        "comments": total_comments,
        "saves": total_saves,
        "shares": total_shares,
        "avg_replay_x": avg_replay_x,
        "avg_watch_time_s": avg_watch_time_s,
        "like_rate_pct": like_rate_pct,
        "share_rate_pct": share_rate_pct,
        "growth_brain": brain,
        "best_reel": best_reel,
        "top_hooks": top_hooks,
        "recent_reels": [
            {
                "id": str(m.get("id", "")),
                "hook": _extract_hook(m.get("caption", "")),
                "views": int(m.get("views") or 0),
                "reach": int(m.get("reach") or 0),
                "replay_x": float(m.get("replay_x") or 0.0),
                "avg_watch_time_s": float(m.get("avg_watch_time_s") or 0.0),
                "saves": int(m.get("saved") or 0),
                "shares": int(m.get("shares") or 0),
                "permalink": str(m.get("permalink") or ""),
            }
            for m in ranked_reels[:8]
        ],
        "history": history,
    }


def update_growth_file(cfg: Config, page: PageConfig, ig, drive, state: State, day_str: str) -> dict:
    data = load_growth(cfg.growth_file)
    prev = (data.get("pages") or {}).get(page.key)
    snap = collect_page_growth(page, ig, drive, state, day_str, cfg.quota_for(page), prev_data=prev)
    data.setdefault("pages", {})[page.key] = snap
    data["updated_at"] = snap["updated_at"]
    save_growth(data, cfg.growth_file)
    return snap


def growth_hooks_for_page(cfg: Config, page_key: str) -> list[str]:
    try:
        data = load_growth(cfg.growth_file)
        p = (data.get("pages") or {}).get(page_key) or {}
        return [str(h).strip() for h in (p.get("top_hooks") or [])[:3] if str(h).strip()]
    except Exception:  # noqa: BLE001
        return []


def format_growth_telegram(
    page_name: str,
    reel_name: str,
    permalink: str,
    snap: dict,
    *,
    dry_run: bool = False,
    first_comment: str = "",
    first_comment_posted: bool = False,
) -> str:
    header = (
        f"🧪 <b>DRY RUN — {esc(page_name)}</b>"
        if dry_run
        else f"✅ <b>Posted on {esc(page_name)}</b>"
    )
    lines = [header, f"🎬 <code>{esc(reel_name)}</code>"]
    if permalink:
        lines.append(f"🔗 {esc(permalink)}")
    fc = (first_comment or "").strip()
    if fc and not dry_run:
        fc_label = "💬 <b>First comment posted:</b>" if first_comment_posted else "💬 <b>First comment (paste manually):</b>"
        lines.extend(["", fc_label, f"<code>{esc(fc)}</code>"])

    username = snap.get("username") or page_name
    followers = int(snap.get("followers_count") or 0)
    delta = int(snap.get("followers_delta") or 0)
    delta_txt = f" ({delta:+d})" if delta != 0 else ""
    meter = snap.get("milestone") or milestone_meter(followers)
    posts_today = int(snap.get("posts_today") or 0)
    quota = int(snap.get("daily_quota") or 0)
    media_count = int(snap.get("media_count") or 0)

    lines.extend([
        "",
        f"📈 <b>Growth Meter (@{esc(username)})</b>",
        f"👥 Followers: <b>{followers:,}</b>{delta_txt} · {meter['stage']}",
        f"🎯 {meter['bar']} {meter['pct']}% → <b>{meter['target_label']}</b>",
        f"🗓 Posts: <b>{media_count}</b> total | Today <b>{posts_today}/{quota}</b>",
    ])

    recent_n = int(snap.get("recent_reels_count") or 0)
    if recent_n > 0:
        views = int(snap.get("views") or 0)
        reach = int(snap.get("reach") or 0)
        replay = float(snap.get("avg_replay_x") or 0.0)
        avg_wt = float(snap.get("avg_watch_time_s") or 0.0)
        saves = int(snap.get("saves") or 0)
        shares = int(snap.get("shares") or 0)
        wt_txt = f" · ⏱ {avg_wt:.1f}s" if avg_wt > 0 else ""
        lines.append(
            f"📊 Last {recent_n} reels: <b>{views:,}</b> views · {reach:,} reach · "
            f"🔁 {replay:.2f}x{wt_txt} · 🔖 {saves:,} · ✈️ {shares:,}"
        )
        brain = snap.get("growth_brain") or {}
        if brain.get("next_action"):
            lines.append(f"🧠 Auto-Tune: <i>{esc(brain['next_action'])}</i>")
        best = snap.get("best_reel") or {}
        if best.get("hook"):
            lines.append(f"🏆 Top hook: <i>{esc(best['hook'])}</i> ({int(best.get('views') or 0):,} views)")

    q_rem = int(snap.get("queue_remaining") or 0)
    runway = float(snap.get("runway_days") or 0.0)
    q_line = f"📦 Drive queue: <b>{q_rem}</b> reel(s) left (~{runway:.1f}d runway)"
    if q_rem <= 1:
        q_line += " ⚠️ Low queue"
    lines.append(q_line)
    return "\n".join(lines)
