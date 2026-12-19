"""Workflow "queue": for each due slot, send the next pending reel to Telegram for approval.

Usage: python -m src.queue_job [--force]
  --force  queue one reel per page right now, ignoring the schedule.
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
import tempfile
from datetime import datetime
from zoneinfo import ZoneInfo

from .caption import generate_caption
from .config import Config, PageConfig, load_config
from .drive import DriveClient
from .log import setup_logging
from .state import State, due_slots
from .telegram import TelegramClient, approval_keyboard, esc

log = logging.getLogger("queue")


def _trending_hashtags(cfg: Config) -> list[str]:
    if not cfg.trends.get("use_in_captions", True):
        return []
    try:
        from .trends import load_trends
        return load_trends().get("suggested_hashtags", [])
    except Exception:  # noqa: BLE001
        return []


def queue_one(cfg: Config, state: State, tg, drive, page: PageConfig) -> bool:
    known = state.known_ids(page.key)
    pending = [f for f in drive.list_videos(page.folder_id) if f["id"] not in known]
    if not pending:
        log.info("[%s] no pending reels in Drive folder", page.key)
        tg.send_message(cfg.telegram_user_id,
                        f"📭 <b>{esc(page.name)}</b>: no pending reels left in Drive.")
        return False
    f = pending[0]
    txt_id, caption = drive.find_caption(page.folder_id, f["name"])
    ai_note = ""
    if not caption and cfg.gemini_api_key:
        try:
            with tempfile.TemporaryDirectory() as tmp:
                vpath = os.path.join(tmp, "reel.mp4")
                drive.download(f["id"], vpath)
                caption = generate_caption(
                    vpath, cfg.gemini_api_key,
                    model=cfg.caption_model,
                    page_name=page.name,
                    trending_hashtags=_trending_hashtags(cfg),
                    max_chars=cfg.video.get("max_caption_chars", 2200),
                    max_hashtags=cfg.video.get("max_hashtags", 30),
                )
            ai_note = " <i>(AI-generated)</i>"
            log.info("[%s] generated AI caption for %s (%d chars)", page.key, f["name"], len(caption))
        except Exception as exc:  # noqa: BLE001
            log.warning("[%s] AI caption failed for %s: %s", page.key, f["name"], exc)
    size_mb = int(f.get("size", 0)) / 1_048_576
    prefix = "🧪 <b>DRY RUN</b>\n" if cfg.dry_run else ""
    text = (
        f"{prefix}🎬 <b>{esc(page.name)}</b> – reel ready for approval\n\n"
        f"<b>File:</b> {esc(f['name'])} ({size_mb:.1f} MB)\n"
        f"<b>Drive:</b> {DriveClient.link(f['id'])}\n\n"
        f"<b>Caption{ai_note}:</b>\n{esc(caption) if caption else '<i>(no caption file)</i>'}"
    )
    msg_id = tg.send_message(cfg.telegram_user_id, text, approval_keyboard(page.key, f["id"]))
    state.add_awaiting(page.key, f["id"], f["name"], txt_id, msg_id,
                       caption=caption if (not txt_id and caption) else None)
    log.info("[%s] queued %s (%s) for approval", page.key, f["name"], f["id"])
    return True


def run_queue(cfg: Config, state: State, tg, drive, now: datetime, force: bool = False,
              save=lambda: None) -> int:
    queued, errors = 0, 0
    for page in cfg.pages.values():
        try:
            page.require("folder_id")
            if force:
                queued += queue_one(cfg, state, tg, drive, page)
                save()
                continue
            due, expired = due_slots(page.times, now, state.slots_done(page.key),
                                     cfg.slot_grace_minutes)
            for key in expired:
                log.warning("[%s] slot %s missed (older than grace period); dropping", page.key, key)
                state.mark_slot(page.key, key)
            for key in due:
                log.info("[%s] slot %s is due", page.key, key)
                queued += queue_one(cfg, state, tg, drive, page)
                state.mark_slot(page.key, key)  # only after the message was sent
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
