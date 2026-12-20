"""Workflow "queue": for each due slot, send the next pending reel to Telegram for approval.

Rules:
  - Per-page daily post quota (default 3) & prompt cap (default 10), resetting at midnight IST.
  - One open pending reel blocks additional scheduled prompts for that page.
  - Picks today's new Drive uploads first, then falls back to earlier leftovers marked "(older reel)".
  - Prefers pre-converted H.264-ready reels first to save conversion time.
  - Flags re-uploaded duplicate filenames (already posted or skipped) instead of asking again.
  - When queue is empty: alerts once per day per page and auto-fires Trend Radar for fresh reels.

Usage: python -m src.queue_job [--force]
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
import tempfile
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from .caption import generate_caption
from .config import Config, PageConfig, load_config
from .drive import DriveClient
from .log import setup_logging
from .state import State, due_slots, load_posted_log
from .telegram import TelegramClient, approval_keyboard, esc

log = logging.getLogger("queue")


def trend_context(cfg: Config) -> dict:
    """Pull live winning hashtags, opening hooks, and SEO keywords from trends.json."""
    if not cfg.trends.get("use_in_captions", True):
        return {}
    try:
        from .trends import load_trends
        d = load_trends()
        pb = d.get("ai_playbook") or {}
        return {
            "trending_hashtags": d.get("suggested_hashtags", []),
            "top_hooks": (pb.get("hook_templates") or []) + (d.get("top_hooks") or []),
            "seo_keywords": pb.get("seo_keywords") or [],
        }
    except Exception:  # noqa: BLE001
        return {}


def format_approval_text(cfg: Config, page: PageConfig, name: str, file_id: str,
                         caption: str, size_mb: float = 0.0, ai_note: str = "",
                         older: bool = False) -> str:
    prefix = "🧪 <b>DRY RUN</b>\n" if cfg.dry_run else ""
    tag = " <i>(older reel)</i>" if older else ""
    sz = f" ({size_mb:.1f} MB)" if size_mb > 0 else ""
    return (
        f"{prefix}🎬 <b>{esc(page.name)}</b> – reel ready for approval{tag}\n\n"
        f"<b>File:</b> {esc(name)}{sz}\n"
        f"<b>Drive:</b> {DriveClient.link(file_id)}\n\n"
        f"<b>Caption{ai_note}:</b>\n{esc(caption) if caption else '<i>(no caption file)</i>'}"
    )


def _file_local_day(f: dict, tz: ZoneInfo) -> str | None:
    ct = f.get("createdTime")
    if not ct:
        return None
    try:
        dt = datetime.fromisoformat(ct.replace("Z", "+00:00"))
        return dt.astimezone(tz).date().isoformat()
    except ValueError:
        return None


def _fire_trends_on_empty(cfg: Config, tg) -> None:
    """Auto-fire Trend Radar when a page's Drive queue runs completely empty."""
    if not cfg.trends.get("enabled", True):
        return
    try:
        from .instagram import InstagramClient
        from .trends import load_trends, run_trends, save_trends
        pkey = cfg.trends.get("page", next(iter(cfg.pages)))
        page = cfg.pages[pkey]
        if not (page.ig_id and page.token):
            return
        ig = InstagramClient(page.ig_id, page.token, cfg.graph_version, host=cfg.graph_host)
        data = run_trends(cfg, ig, tg, datetime.now(timezone.utc), load_trends())
        save_trends(data)
        log.info("auto-fired Trend Radar because queue was empty")
    except Exception as exc:  # noqa: BLE001
        log.warning("auto-firing Trend Radar failed: %s", exc)


def queue_one(
    cfg: Config,
    state: State,
    tg,
    drive,
    page: PageConfig,
    *,
    now: datetime | None = None,
    force: bool = False,
    on_empty_trends=None,
) -> bool:
    tz = ZoneInfo(cfg.timezone)
    now = now or datetime.now(tz)
    day_str = now.date().isoformat()

    if not force:
        if state.posts_today(page.key, day_str) >= cfg.daily_post_quota:
            log.info("[%s] daily post quota (%d) already met for %s", page.key, cfg.daily_post_quota, day_str)
            return False
        if state.prompts_today(page.key, day_str) >= cfg.max_prompts_per_day:
            log.info("[%s] daily prompt cap (%d) reached for %s", page.key, cfg.max_prompts_per_day, day_str)
            return False
        if state.has_open_prompt(page.key):
            log.info("[%s] an approval prompt is already open; skipping new prompt", page.key)
            return False

    known_ids = state.known_ids(page.key)
    known_names = state.known_names(page.key)
    logged_ids, logged_names = load_posted_log(cfg.posted_log)
    all_seen_names = known_names | logged_names
    flagged_dups: list = state.data.setdefault("flagged_duplicates", [])

    pending: list[dict] = []
    for f in drive.list_videos(page.folder_id):
        fid = f["id"]
        if fid in known_ids or fid in logged_ids:
            continue
        lname = f["name"].strip().lower()
        if lname in all_seen_names:
            if fid not in flagged_dups:
                flagged_dups.append(fid)
                if len(flagged_dups) > 500:
                    del flagged_dups[:-500]
                log.info("[%s] duplicate filename skipped: %s (%s)", page.key, f["name"], fid)
                tg.send_message(
                    cfg.telegram_user_id,
                    f"⚠️ <b>{esc(page.name)}</b>: skipped duplicate <code>{esc(f['name'])}</code> "
                    "(already posted or skipped earlier).",
                )
            continue
        pending.append(f)

    if not pending:
        log.info("[%s] no pending reels in Drive folder", page.key)
        if force or not state.empty_alerted_today(page.key, day_str):
            tg.send_message(
                cfg.telegram_user_id,
                f"📭 <b>{esc(page.name)}</b>: queue empty – no pending reels left in Drive.\n"
                "Firing Trend Radar to find fresh trending reels…",
            )
            state.mark_empty_alerted(page.key, day_str)
            if on_empty_trends is not None:
                on_empty_trends()
            else:
                _fire_trends_on_empty(cfg, tg)
        return False

    # Prefer today's new uploads first; fall back to earlier leftovers marked "(older reel)"
    today_vids = [f for f in pending if _file_local_day(f, tz) == day_str]
    older_vids = [f for f in pending if _file_local_day(f, tz) != day_str]
    ready_set = set(state.data.get("ready_h264", []))

    if today_vids:
        pool, is_older = today_vids, False
    else:
        pool, is_older = older_vids, bool(any(f.get("createdTime") for f in older_vids))

    # Prefer already H.264-ready files first so zero time is wasted converting
    pool_sorted = sorted(pool, key=lambda x: (0 if x["id"] in ready_set else 1))
    f = pool_sorted[0]

    txt_id, caption = drive.find_caption(page.folder_id, f["name"])
    ai_note = ""
    if not caption and cfg.gemini_api_key:
        try:
            tc = trend_context(cfg)
            with tempfile.TemporaryDirectory() as tmp:
                vpath = os.path.join(tmp, "reel.mp4")
                drive.download(f["id"], vpath)
                caption = generate_caption(
                    vpath, cfg.gemini_api_key,
                    model=cfg.caption_model,
                    page_name=page.name,
                    trending_hashtags=tc.get("trending_hashtags"),
                    top_hooks=tc.get("top_hooks"),
                    seo_keywords=tc.get("seo_keywords"),
                    max_chars=cfg.video.get("max_caption_chars", 2200),
                    max_hashtags=cfg.video.get("ai_max_hashtags", 12),
                )
            ai_note = " <i>(AI-generated)</i>"
            log.info("[%s] generated AI caption for %s (%d chars)", page.key, f["name"], len(caption))
        except Exception as exc:  # noqa: BLE001
            log.warning("[%s] AI caption failed for %s: %s", page.key, f["name"], exc)

    size_mb = int(f.get("size", 0)) / 1_048_576
    text = format_approval_text(cfg, page, f["name"], f["id"], caption, size_mb, ai_note, older=is_older)
    msg_id = tg.send_message(cfg.telegram_user_id, text, approval_keyboard(page.key, f["id"]))
    state.add_awaiting(
        page.key, f["id"], f["name"], txt_id, msg_id,
        caption=caption if (not txt_id and caption) else None,
        queued_day=day_str,
    )
    state.inc_prompts(page.key, day_str)
    log.info("[%s] queued %s (%s) for approval (older=%s, prompts_today=%d)",
             page.key, f["name"], f["id"], is_older, state.prompts_today(page.key, day_str))
    return True


def run_queue(cfg: Config, state: State, tg, drive, now: datetime, force: bool = False,
              save=lambda: None, on_empty_trends=None) -> int:
    queued, errors = 0, 0
    for page in cfg.pages.values():
        try:
            page.require("folder_id")
            if force:
                queued += queue_one(cfg, state, tg, drive, page, now=now, force=True,
                                    on_empty_trends=on_empty_trends)
                save()
                continue
            due, expired = due_slots(page.times, now, state.slots_done(page.key),
                                     cfg.slot_grace_minutes)
            for key in expired:
                log.warning("[%s] slot %s missed (older than grace period); dropping", page.key, key)
                state.mark_slot(page.key, key)
            for key in due:
                log.info("[%s] slot %s is due", page.key, key)
                queued += queue_one(cfg, state, tg, drive, page, now=now, force=False,
                                    on_empty_trends=on_empty_trends)
                state.mark_slot(page.key, key)
                save()
        except Exception as exc:  # noqa: BLE001 – one page must not break the other
            errors += 1
            log.exception("[%s] queue failed", page.key)
            try:
                tg.send_message(cfg.telegram_user_id,
                                f"⚠️ Queue error for <b>{esc(page.name)}</b>:\n<code>{esc(str(exc))}</code>")
            except Exception:  # noqa: BLE001
                log.exception("could not report error to Telegram")
    state.prune_slots(now)
    log.info("queued %d reel(s), %d error(s)", queued, errors)
    return errors


def main(argv=None) -> int:
    setup_logging()
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args(argv)
    cfg = load_config()
    cfg.require("telegram_token", "telegram_user_id", "google_sa_info")
    state = State.load(cfg.state_file)
    tg = TelegramClient(cfg.telegram_token)
    drive = DriveClient(cfg.google_sa_info)
    now = datetime.now(ZoneInfo(cfg.timezone))
    log.info("queue run at %s (dry_run=%s)", now.isoformat(timespec="minutes"), cfg.dry_run)
    try:
        errors = run_queue(cfg, state, tg, drive, now, args.force,
                           save=lambda: state.save(cfg.state_file))
    finally:
        state.save(cfg.state_file)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
