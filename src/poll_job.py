"""Workflow "poll": process Telegram button taps, slash commands, reminders, and auto-post.

Key behaviors:
  - Skip: moves file to skipped/, logs (skipped), and immediately sends the next reel if daily quota < 3.
  - Rewrite Caption: max 3 rewrites/reel, keeps old caption on failure, trims to IG limits.
  - Invalid video: tries auto_transcode; if still invalid, moves to invalid/ and immediately sends next reel.
  - Stage-split retries: upload/processing retried 3x; final publish timeout checks IG recent posts and marks
    `uncertain` instead of blindly double-posting.
  - Telegram-first finalize: sends "Posted ✅ + link" BEFORE Drive cleanup & optional H.264 pre-conversion.
  - 30-min approval timer: reminds every 5 min; at 30 min auto-posts and sends alerts every 4 min for 15 min.

Usage: python -m src.poll_job
"""
from __future__ import annotations

import logging
import os
import re
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable
from zoneinfo import ZoneInfo

from . import video
from .config import Config, PageConfig, load_config
from .drive import DriveClient
from .instagram import InstagramClient, stage_github_asset
from .log import setup_logging
from .retry import PermanentError, RetryError, with_retry
from .state import (AWAITING, DRY_RUN_OK, FAILED, INVALID, POSTED, PUBLISHING, SKIPPED,
                    TERMINAL, UNCERTAIN, State, append_posted_log)
from .telegram import TelegramClient, approval_keyboard, esc, parse_callback

log = logging.getLogger("poll")
# Max silence between listener ticks before we consider the bot to have been offline
HEARTBEAT_GAP_MINUTES = 5


class QuotaExceeded(PermanentError):
    pass


class ValidationFailed(PermanentError):
    pass


class UncertainPublishError(PermanentError):
    """Raised when final media_publish outcome is ambiguous (timeout/network drop)."""


@dataclass
class Context:
    cfg: Config
    state: State
    telegram: object
    drive: object
    ig_factory: Callable[[PageConfig], object]
    sleep: Callable[[float], None] = time.sleep
    probe: Callable[[str], video.VideoInfo] = video.probe
    transcode: Callable[[str, str], None] | None = video.transcode
    stage_video: Callable | None = None
    save: Callable[[], None] = lambda: None
    now_fn: Callable[[], datetime] = lambda: datetime.now(timezone.utc)
    seen: set = field(default_factory=set)
    prepare_videos: bool = False

    def retry(self, fn, what):
        return with_retry(fn, attempts=self.cfg.retry_attempts,
                          base_delay=self.cfg.retry_base_delay, what=what, sleep=self.sleep)

    def notify(self, text: str, buttons: list | None = None) -> int | None:
        try:
            if buttons is not None:
                return self.telegram.send_message(self.cfg.telegram_user_id, text, buttons=buttons)
            return self.telegram.send_message(self.cfg.telegram_user_id, text)
        except Exception:  # noqa: BLE001
            log.exception("failed to send Telegram notification")
            return None

    def edit(self, item: dict, text: str, buttons: list | None = None) -> None:
        if item.get("message_id"):
            if buttons is not None:
                self.telegram.edit_message_text(self.cfg.telegram_user_id, item["message_id"], text, buttons=buttons)
            else:
                self.telegram.edit_message_text(self.cfg.telegram_user_id, item["message_id"], text)

    def local_now(self) -> datetime:
        return self.now_fn().astimezone(ZoneInfo(self.cfg.timezone))


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------- entry points
def process_updates(ctx: Context, long_poll: int = 0) -> int:
    updates = ctx.telegram.get_updates(offset=ctx.state.offset, timeout=long_poll) if long_poll \
        else ctx.telegram.get_updates(offset=ctx.state.offset)
    log.info("received %d update(s)", len(updates))
    for upd in updates:
        ctx.state.offset = upd["update_id"] + 1
        try:
            res = handle_update(upd, ctx)
            cb_data = (upd.get("callback_query") or {}).get("data")
            msg_txt = (upd.get("message") or {}).get("text")
            log.info("update %s (%s) -> %s", upd.get("update_id"), cb_data or (msg_txt or "")[:30], res)
        except Exception as exc:  # noqa: BLE001
            log.exception("unhandled error for update %s", upd.get("update_id"))
            ctx.notify(f"⚠️ Internal error: <code>{esc(str(exc))}</code>")
        ctx.save()
    return len(updates)


def tick_timers(ctx: Context) -> list[str]:
    """Handle 5-min approval reminders, 30-min auto-post, and 15-min post-approval alerts."""
    now = ctx.now_fn()
    actions: list[str] = []
    timeout_m = ctx.cfg.approval_timeout_minutes
    rem_m = ctx.cfg.reminder_interval_minutes
    alert_win_m = ctx.cfg.autopost_alert_minutes
    alert_int_m = ctx.cfg.autopost_alert_interval_minutes

    for file_id, item in list(ctx.state.items.items()):
        page = ctx.cfg.pages.get(item.get("page", ""))
        if not page:
            continue

        # 1. Awaiting approval -> remind every 5 min, auto-post at 30 min.
        # FAIL-SAFE: the 30-min clock only counts time the bot was actually listening
        # (heartbeat every tick). If it was offline (crash / no runner), the window restarts
        # instead of auto-posting a reel you may have tried to skip.
        if item.get("status") == AWAITING and timeout_m > 0:
            q_at = _parse_iso(item.get("queued_at"))
            if not q_at:
                continue
            gap = timedelta(minutes=HEARTBEAT_GAP_MINUTES)
            last_hb = _parse_iso(item.get("last_heartbeat"))
            since = _parse_iso(item.get("listen_since"))
            hb_fields = {"last_heartbeat": _iso(now)}
            if since is None or last_hb is None or (now - last_hb) > gap:
                offline_from = last_hb or q_at
                if (now - offline_from) > gap:
                    tz = ZoneInfo(ctx.cfg.timezone)
                    ctx.notify(
                        f"⚠️ <b>{esc(page.name)}</b>: I was offline from "
                        f"{offline_from.astimezone(tz):%I:%M %p} to {now.astimezone(tz):%I:%M %p} "
                        f"and may have missed your taps on <code>{esc(item['name'])}</code>.\n"
                        f"Nothing was posted. Tap ✅ Post or ❌ Skip again — the {timeout_m}-min "
                        "auto-post timer restarted now."
                    )
                    actions.append(f"offline_restart:{file_id}")
                since = now
                hb_fields["listen_since"] = _iso(now)
            ctx.state.mark(file_id, AWAITING, **hb_fields)
            ctx.save()
            start = max(q_at, since)
            elapsed_m = (now - start).total_seconds() / 60.0
            if elapsed_m >= timeout_m:
                log.info("[%s] %s: listened %.1fm with no tap (>= %dm) – auto-posting!",
                         page.key, item["name"], elapsed_m, timeout_m)
                if ctx.state.begin_publish(file_id):
                    ctx.save()
                    res = _run_publish_guarded(ctx, page, file_id, item, auto_posted=True)
                    actions.append(f"autopost:{file_id}:{res}")
                    ctx.save()
                continue
            if rem_m > 0 and elapsed_m >= rem_m:
                last_r = _parse_iso(item.get("last_reminder_at"))
                last_r = max(last_r, start) if last_r else start
                if (now - last_r).total_seconds() / 60.0 >= rem_m:
                    left = max(1, int(round(timeout_m - elapsed_m)))
                    ctx.notify(
                        f"⏰ <b>Reminder ({esc(page.name)})</b>: <code>{esc(item['name'])}</code> "
                        f"is waiting for your approval.\n"
                        f"Tap ✅ Post or ❌ Skip — auto-posting in <b>~{left} min</b>."
                    )
                    ctx.state.mark(file_id, AWAITING, last_reminder_at=_iso(now))
                    ctx.save()
                    actions.append(f"remind:{file_id}")

        # 2. Auto-posted without approval -> alert every 4 min for 15 min
        elif item.get("status") == POSTED and item.get("auto_posted_at") and not item.get("autopost_alerts_done"):
            ap_at = _parse_iso(item.get("auto_posted_at"))
            if not ap_at:
                continue
            since_m = (now - ap_at).total_seconds() / 60.0
            if since_m > alert_win_m:
                ctx.state.mark(file_id, POSTED, autopost_alerts_done=True)
                ctx.save()
                actions.append(f"autopost_alerts_done:{file_id}")
                continue
            last_a = _parse_iso(item.get("last_autopost_alert_at")) or ap_at
            if alert_int_m > 0 and (now - last_a).total_seconds() / 60.0 >= alert_int_m:
                mins = int(round(since_m))
                link = item.get("permalink") or ""
                ctx.notify(
                    f"🔔 <b>Alert ({esc(page.name)})</b>: <code>{esc(item['name'])}</code> was "
                    f"<b>posted without your approval</b> ({mins} min ago).\n{esc(link)}"
                )
                cnt = int(item.get("autopost_alerts_sent", 1)) + 1
                ctx.state.mark(file_id, POSTED, last_autopost_alert_at=_iso(now), autopost_alerts_sent=cnt)
                ctx.save()
                actions.append(f"autopost_alert:{file_id}:{cnt}")

    return actions


def handle_update(upd: dict, ctx: Context) -> str:
    cb = upd.get("callback_query")
    msg = upd.get("message")
    sender = (cb or msg or {}).get("from", {}).get("id")
    if sender != ctx.cfg.telegram_user_id:
        log.warning("ignoring update %s from unauthorized user %s", upd.get("update_id"), sender)
        return "unauthorized"
    if msg:
        raw_parts = (msg.get("text") or "").strip().split()
        cmd = raw_parts[0].split("@")[0].lower() if raw_parts else ""
        arg = raw_parts[1].strip() if len(raw_parts) > 1 else ""
        if cmd == "/status":
            ctx.notify(status_summary(ctx.state, ctx.cfg))
            return "status"
        if cmd == "/pending":
            ctx.notify(pending_summary(ctx.state, ctx.cfg))
            return "pending"
        if cmd == "/queue":
            return queue_now(ctx, page_filter=arg)
        if cmd == "/trends":
            return trends_now(ctx)
        if cmd in ("/help", "/start"):
            ctx.notify("Commands:\n/status – counts per status\n/pending – reels awaiting your tap\n"
                       "/queue [page] – queue the next reel for all active pages (or one, e.g. /queue page2)\n"
                       "/trends – run AI Trend Radar right now")
            return "help"
        return "ignored"
    if not cb:
        return "ignored"

    parsed = parse_callback(cb.get("data", ""))
    if not parsed:
        ctx.telegram.answer_callback(cb["id"], "Unknown action")
        return "bad_callback"
    action, page_key, file_id = parsed

    # Post/Skip: one tap per reel. Rewrite: every tap counts (up to max_rewrites).
    seen_key = ("rewrite", cb.get("id")) if action == "rewrite" else (action, file_id)
    if seen_key in ctx.seen:
        ctx.telegram.answer_callback(cb["id"], "Already handled")
        return "duplicate"
    ctx.seen.add(seen_key)

    item = ctx.state.get(file_id)
    page = ctx.cfg.pages.get(page_key)
    if not item or not page or item["page"] != page_key:
        ctx.telegram.answer_callback(cb["id"], "Unknown or expired item")
        return "unknown_item"
    if action == "skip":
        return handle_skip(ctx, cb, page, file_id, item)
    if action == "rewrite":
        return handle_rewrite(ctx, cb, page, file_id, item)
    return handle_post(ctx, cb, page, file_id, item)


# ---------------------------------------------------------------- rewrite caption (max 3)
def handle_rewrite(ctx: Context, cb: dict, page: PageConfig, file_id: str, item: dict) -> str:
    if item["status"] in TERMINAL:
        ctx.telegram.answer_callback(cb["id"], f"Already {item['status']}")
        ctx.notify(f"ℹ️ Can't rewrite caption: <code>{esc(item['name'])}</code> is already "
                   f"<b>{esc(item['status'])}</b>.")
        return "duplicate"
    count = int(item.get("rewrite_count", 0))
    if count >= ctx.cfg.max_rewrites:
        ctx.telegram.answer_callback(cb["id"], f"Max {ctx.cfg.max_rewrites} rewrites reached")
        ctx.notify(f"ℹ️ Max {ctx.cfg.max_rewrites} caption rewrites reached for "
                   f"<code>{esc(item['name'])}</code>. Tap ✅ Post or ❌ Skip.")
        return "max_rewrites"
    if not ctx.cfg.gemini_api_key:
        ctx.telegram.answer_callback(cb["id"], "Add GEMINI_API_KEY first")
        return "no_gemini_key"

    from .caption import ANGLE_ORDER, generate_caption, trim_caption
    from .queue_job import format_approval_text, trend_context

    angle = ANGLE_ORDER[count % len(ANGLE_ORDER)]
    ctx.telegram.answer_callback(cb["id"], f"Rewriting ({angle}, {count + 1}/{ctx.cfg.max_rewrites})…")
    ctx.notify(f"✍️ Rewriting caption for <code>{esc(item['name'])}</code> "
               f"({count + 1}/{ctx.cfg.max_rewrites})… the card will update in ~30s.")
    credit = (item.get("permission") or {}).get("creator", "")
    try:
        tc = trend_context(ctx.cfg, page)
        from . import prepare as prep
        with tempfile.TemporaryDirectory() as tmp:
            vpath = prep.get_prepared(file_id) or os.path.join(tmp, "reel.mp4")
            if not os.path.exists(vpath):
                ctx.retry(lambda: ctx.drive.download(file_id, vpath), "download for caption rewrite")
            new_cap = generate_caption(
                vpath, ctx.cfg.gemini_api_key,
                model=ctx.cfg.caption_model,
                page_name=page.name,
                angle=angle,
                niche=page.niche,
                language=page.language,
                cta_style=page.cta_style,
                seed_hashtags=page.seed_hashtags,
                trending_hashtags=tc.get("trending_hashtags"),
                top_hooks=tc.get("top_hooks"),
                seo_keywords=tc.get("seo_keywords"),
                credit_handle=credit,
                max_chars=ctx.cfg.video.get("max_caption_chars", 2200),
                max_hashtags=min(ctx.cfg.video.get("ai_max_hashtags", 12),
                                 ctx.cfg.video.get("max_hashtags", 30)),
            )
        new_cap = trim_caption(
            new_cap,
            max_chars=ctx.cfg.video.get("max_caption_chars", 2200),
            max_hashtags=ctx.cfg.video.get("max_hashtags", 30),
        )
    except Exception as exc:  # noqa: BLE001 – keep old caption untouched on failure
        log.exception("caption rewrite failed")
        ctx.notify(f"⚠️ Caption rewrite failed (old caption kept): <code>{esc(str(exc))[:500]}</code>")
        return "error"

    ctx.state.mark(file_id, item["status"], caption=new_cap, txt_id=None, rewrite_count=count + 1)
    ctx.save()
    text = format_approval_text(ctx.cfg, page, item["name"], file_id, new_cap,
                                ai_note=f" <i>(AI • {angle} {count + 1}/{ctx.cfg.max_rewrites})</i>")
    ctx.edit(item, text, buttons=approval_keyboard(page.key, file_id))
    log.info("[%s] rewrote caption for %s (%d/%d, angle=%s)", page.key, item["name"],
             count + 1, ctx.cfg.max_rewrites, angle)
    return "rewritten"


# ---------------------------------------------------------------- skip -> instant next reel
def _queue_next_for_page(ctx: Context, page: PageConfig) -> bool:
    """Immediately offer the next reel for `page` if daily post quota & prompt cap allow."""
    from .queue_job import queue_one
    try:
        return queue_one(
            ctx.cfg, ctx.state, ctx.telegram, ctx.drive, page,
            now=ctx.local_now(), force=False,
            on_empty_trends=lambda: _run_trends_safe(ctx, page),
            prepare_video=ctx.prepare_videos,
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("[%s] could not queue next reel: %s", page.key, exc)
        return False


def _run_trends_safe(ctx: Context, page: PageConfig) -> None:
    if not ctx.cfg.trends.get("enabled", True):
        return
    try:
        from .trends import load_trends, run_trends, save_trends
        pkey = ctx.cfg.trends.get("page", page.key)
        tpage = ctx.cfg.pages.get(pkey, page)
        if not (tpage.ig_id and tpage.token):
            return
        data = run_trends(ctx.cfg, ctx.ig_factory(tpage), ctx.telegram, ctx.now_fn(), load_trends())
        save_trends(data)
    except Exception as exc:  # noqa: BLE001
        log.warning("auto Trend Radar on empty queue failed: %s", exc)


def handle_skip(ctx: Context, cb: dict, page: PageConfig, file_id: str, item: dict) -> str:
    if not ctx.state.can_skip(file_id):
        ctx.telegram.answer_callback(cb["id"], "Already handled")
        return "duplicate"
    ctx.telegram.answer_callback(cb["id"], "Skipping…")
    try:
        _move_item(ctx, page, file_id, item, "skipped")
    except Exception as exc:  # noqa: BLE001
        log.exception("skip failed")
        ctx.notify(f"❌ Could not move <b>{esc(item['name'])}</b> to skipped:\n<code>{esc(str(exc))}</code>")
        return "error"
    ctx.state.mark(file_id, SKIPPED)
    from . import prepare as prep
    prep.discard(file_id)
    append_posted_log(ctx.cfg.posted_log, page.key, file_id, item["name"], SKIPPED)
    ctx.edit(item, f"⏭ <b>{esc(page.name)}</b>: skipped {esc(item['name'])}")
    ctx.save()
    log.info("[%s] skipped %s", page.key, item["name"])
    # Immediately offer the next reel if today's post quota (<3) & prompt cap (<10) allow
    _queue_next_for_page(ctx, page)
    ctx.save()
    return "skipped"


# ---------------------------------------------------------------- post
def handle_post(ctx: Context, cb: dict, page: PageConfig, file_id: str, item: dict) -> str:
    if item["status"] in TERMINAL or not ctx.state.begin_publish(file_id):
        ctx.telegram.answer_callback(cb["id"], f"Already {item['status']}")
        return "duplicate"
    ctx.save()
    ctx.telegram.answer_callback(cb["id"], "Dry run…" if ctx.cfg.dry_run else "Publishing…")
    return _run_publish_guarded(ctx, page, file_id, item, auto_posted=False)


def _run_publish_guarded(ctx: Context, page: PageConfig, file_id: str, item: dict,
                         auto_posted: bool = False, autonomous: bool = False) -> str:
    kb = None if autonomous else approval_keyboard(page.key, file_id)
    try:
        return publish_item(ctx, page, file_id, item, auto_posted=auto_posted, autonomous=autonomous)
    except QuotaExceeded as exc:
        if autonomous:
            ctx.notify(f"⏳ <b>{esc(page.name)}</b>: {esc(str(exc))}")
            ctx.state.mark(file_id, AWAITING, error=str(exc), autonomous=True)
        else:
            mid = ctx.notify(f"⏳ <b>{esc(page.name)}</b>: {esc(str(exc))}\nTap ✅ Post below to retry later.", buttons=kb)
            ctx.state.mark(file_id, AWAITING, error=str(exc), **({"message_id": mid} if mid else {}))
        return "quota"
    except ValidationFailed as exc:
        ctx.state.mark(file_id, INVALID, error=str(exc), **({"autonomous": True} if autonomous else {}))
        try:
            _move_item(ctx, page, file_id, item, "invalid", force_move=True)
        except Exception:  # noqa: BLE001
            log.warning("could not move invalid file %s to invalid/", item["name"])
        if not autonomous:
            ctx.edit(item, f"🚫 <b>{esc(page.name)}</b>: {esc(item['name'])} moved to invalid/")
        ctx.notify(
            f"🚫 <b>{esc(page.name)}</b>: <code>{esc(item['name'])}</code> failed validation and was moved to <code>invalid/</code>:\n"
            f"{esc(str(exc))}\nTrying next reel…"
        )
        ctx.save()
        _queue_next_for_page(ctx, page)
        return "invalid"
    except UncertainPublishError as exc:
        if autonomous:
            ctx.notify(
                f"⚠️ <b>{esc(page.name)}</b>: publish status is <b>UNCERTAIN</b> for <code>{esc(item['name'])}</code>:\n"
                f"<code>{esc(str(exc))[:800]}</code>\n"
                "Stopped to avoid double-posting."
            )
            ctx.state.mark(file_id, UNCERTAIN, error=str(exc), autonomous=True)
        else:
            mid = ctx.notify(
                f"⚠️ <b>{esc(page.name)}</b>: final publish status is <b>UNCERTAIN</b> for {esc(item['name'])}:\n"
                f"<code>{esc(str(exc))[:800]}</code>\n"
                "Check your Instagram profile first to avoid double-posting. "
                "Tapping ✅ Post below checks your recent posts automatically before retrying.",
                buttons=kb,
            )
            ctx.state.mark(file_id, UNCERTAIN, error=str(exc), **({"message_id": mid} if mid else {}))
        return "uncertain"
    except Exception as exc:  # noqa: BLE001
        log.exception("publish failed")
        if autonomous:
            ctx.notify(
                f"❌ <b>{esc(page.name)}</b>: auto-publish failed for <code>{esc(item['name'])}</code>:\n"
                f"<code>{esc(str(exc))[:1500]}</code>"
            )
            ctx.state.mark(file_id, FAILED, error=str(exc), autonomous=True)
        else:
            mid = ctx.notify(
                f"❌ <b>{esc(page.name)}</b>: publishing {esc(item['name'])} failed:\n"
                f"<code>{esc(str(exc))[:1500]}</code>\nTap below to retry, skip, or rewrite:",
                buttons=kb,
            )
            ctx.state.mark(file_id, FAILED, error=str(exc), **({"message_id": mid} if mid else {}))
        return "failed"


def _find_recent_post(ig, caption: str, now: datetime, window_minutes: int = 20) -> tuple[str, str] | None:
    """Check recent published media on the IG account to detect whether an uncertain publish succeeded."""
    if not hasattr(ig, "recent_media"):
        return None
    try:
        recent = ig.recent_media(limit=6)
    except Exception:  # noqa: BLE001
        return None
    norm_cap = " ".join((caption or "").split()).lower()
    cutoff = now - timedelta(minutes=window_minutes)
    for m in recent:
        ts = _parse_iso(m.get("timestamp"))
        if ts and ts < cutoff:
            continue
        mcap = " ".join((m.get("caption") or "").split()).lower()
        if norm_cap and mcap == norm_cap:
            return m.get("id", ""), m.get("permalink", "")
    return None


_FIRST_COMMENT_RE = re.compile(r"^\s*FIRST[ _]COMMENT\s*:\s*", re.IGNORECASE | re.MULTILINE)


def split_caption_and_first_comment(raw_text: str) -> tuple[str, str]:
    """Split optional trailing `FIRST_COMMENT:` line from a Drive caption sidecar.

    Returns `(ig_caption, first_comment)`. Never leaves `FIRST_COMMENT:` inside `ig_caption`.
    """
    text = raw_text or ""
    m = _FIRST_COMMENT_RE.search(text)
    if not m:
        return text.strip(), ""
    cap = text[:m.start()].rstrip()
    fc = text[m.end():].strip()
    return cap, fc


def publish_item(ctx: Context, page: PageConfig, file_id: str, item: dict,
                 auto_posted: bool = False, autonomous: bool = False) -> str:
    page.require("ig_id", "token", "folder_id")
    ig = ctx.ig_factory(page)
    drive = ctx.drive

    if item.get("txt_id"):
        raw_caption = ctx.retry(lambda: drive.read_text(item["txt_id"]), "read caption")
    else:
        raw_caption = item.get("caption") or ""
    caption, sidecar_fc = split_caption_and_first_comment(raw_caption)
    first_comment = sidecar_fc or (page.first_comment_template or "").strip()

    # --- Stage 0: idempotency & uncertain-publish verification ---
    cid = item.get("container_id")
    if cid and not ctx.cfg.dry_run:
        st = ctx.retry(lambda: ig.container_status(cid), "check container status")
        if st.startswith("PUBLISHED"):
            log.warning("container %s already PUBLISHED – finalizing without re-posting", cid)
            return finalize(ctx, page, file_id, item, item.get("media_id"), auto_posted=auto_posted, autonomous=autonomous)
        found = _find_recent_post(ig, caption, ctx.now_fn())
        if found:
            log.warning("matching recent post %s found on IG – finalizing without double-post", found[0])
            return finalize(ctx, page, file_id, item, found[0], permalink=found[1], auto_posted=auto_posted, autonomous=autonomous)

    local_path = str(item.get("local_path") or "").strip()
    is_local = bool(local_path and os.path.exists(local_path))

    if not is_local:
        posted_folder = ctx.retry(lambda: drive.ensure_subfolder(page.folder_id, "posted"), "find posted folder")
        if posted_folder in ctx.retry(lambda: drive.get_parents(file_id), "read file parents"):
            log.warning("%s is already in posted/ – marking as posted", item["name"])
            return finalize(ctx, page, file_id, item, item.get("media_id"), auto_posted=auto_posted, autonomous=autonomous)

    errs = video.validate_caption(caption, ctx.cfg.video)

    from . import prepare as prep
    ready = None if is_local else prep.get_prepared(file_id)
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "reel.mp4")
        if is_local:
            log.info("[%s] using local cloud-produced video for %s", page.key, item["name"])
            path = local_path
        elif ready:
            # Prepared before the card was sent: skip download & conversion, go straight to Instagram
            log.info("[%s] using pre-prepared video for %s", page.key, item["name"])
            path = ready
        else:
            ctx.retry(lambda: drive.download(file_id, path), "download from Drive")
        try:
            info = ctx.probe(path)
        except ValueError as exc:
            raise ValidationFailed(str(exc)) from exc
        vid_errs = video.validate(info, ctx.cfg.video)
        if vid_errs and ctx.cfg.video.get("auto_transcode", True) and ctx.transcode:
            log.info("[%s] %s needs conversion (%s) – transcoding", page.key, item["name"], "; ".join(vid_errs))
            fixed = os.path.join(tmp, "reel_fixed.mp4")
            try:
                ctx.transcode(path, fixed)
                path = fixed
                info = ctx.probe(path)
                vid_errs = video.validate(info, ctx.cfg.video)
            except (ValueError, RuntimeError) as exc:
                vid_errs.append(f"auto-transcode failed: {exc}")
        errs += vid_errs
        if errs:
            raise ValidationFailed("; ".join(errs))

        if ctx.cfg.dry_run:
            ctx.state.mark(file_id, DRY_RUN_OK, **({"autonomous": True} if autonomous else {}))
            if autonomous:
                from .growth import format_growth_telegram, update_growth_file
                try:
                    snap = update_growth_file(ctx.cfg, page, ig, drive, ctx.state,
                                              item.get("queued_day") or ctx.local_now().date().isoformat())
                    ctx.notify(format_growth_telegram(page.name, item["name"], "", snap, dry_run=True))
                except Exception as exc:  # noqa: BLE001
                    log.warning("[%s] dry-run growth update failed: %s", page.key, exc)
                    ctx.notify(f"🧪 DRY RUN – <b>{esc(page.name)}</b>: <code>{esc(item['name'])}</code> is valid ({esc(info.summary())}). Nothing was posted.")
            else:
                ctx.notify(f"🧪 DRY RUN – <b>{esc(page.name)}</b>: {esc(item['name'])} is valid "
                           f"({esc(info.summary())}) and would be published now. Nothing was posted.")
            return "dry_run"

        used, total = ctx.retry(ig.publishing_limit, "check publishing limit")
        log.info("[%s] publishing quota %d/%d", page.key, used, total)
        if used >= total:
            raise QuotaExceeded(f"publishing limit reached ({used}/{total} in last 24h)")

        # --- Stage 1: Upload & container processing (safe to retry 3x) ---
        # Prefer async `video_url` via ephemeral GitHub release asset when GITHUB_TOKEN +
        # GITHUB_REPOSITORY are available (avoids Meta rupload's ~34s proxy timeout on 1080p/long reels).
        gh_token = os.environ.get("GITHUB_TOKEN", "").strip()
        gh_repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
        stager = ctx.stage_video
        if stager is None and gh_token and gh_repo and hasattr(ig, "create_url_container"):
            stager = lambda p: stage_github_asset(p, gh_repo, gh_token)

        cid = None
        if stager is not None and hasattr(ig, "create_url_container"):
            try:
                with stager(path) as public_url:
                    def create_url_wait() -> str:
                        new_cid = ig.create_url_container(public_url, caption)
                        ctx.state.mark(file_id, PUBLISHING, container_id=new_cid)
                        ctx.save()
                        ig.wait_until_finished(new_cid, ctx.cfg.publish_poll_interval,
                                               ctx.cfg.publish_timeout, sleep=ctx.sleep)
                        return new_cid

                    cid = ctx.retry(create_url_wait, "create/process reel container")
            except (RetryError, PermanentError):
                raise
            except Exception as exc:  # noqa: BLE001
                log.warning("[%s] async video_url staging failed (%s) – falling back to rupload", page.key, exc)

        if cid is None:
            def create_upload_wait() -> str:
                new_cid, uri = ig.create_resumable_container(caption)
                ctx.state.mark(file_id, PUBLISHING, container_id=new_cid)
                ctx.save()
                ctx.sleep(5)  # Meta's rupload often rejects bytes sent immediately after container creation
                ig.upload(new_cid, path, uri)
                ig.wait_until_finished(new_cid, ctx.cfg.publish_poll_interval,
                                       ctx.cfg.publish_timeout, sleep=ctx.sleep)
                return new_cid

            cid = ctx.retry(create_upload_wait, "create/upload reel container")

        # --- Stage 2: Final media_publish (never blindly retry — check status & recent posts!) ---
        try:
            media_id = ig.publish(cid)
        except Exception as exc:  # noqa: BLE001
            log.warning("media_publish threw (%s) – checking container & recent posts before deciding", exc)
            try:
                if ig.container_status(cid).startswith("PUBLISHED"):
                    found = _find_recent_post(ig, caption, ctx.now_fn())
                    return finalize(ctx, page, file_id, item,
                                    found[0] if found else "", permalink=found[1] if found else "",
                                    auto_posted=auto_posted, autonomous=autonomous)
            except Exception:  # noqa: BLE001
                pass
            found = _find_recent_post(ig, caption, ctx.now_fn())
            if found:
                return finalize(ctx, page, file_id, item, found[0], permalink=found[1], auto_posted=auto_posted, autonomous=autonomous)
            raise UncertainPublishError(f"media_publish failed/timed out for container {cid}: {exc}") from exc

        ctx.state.mark(file_id, PUBLISHING, media_id=media_id)
        ctx.save()

        # --- Stage 2b: Optional Viral Boosters (First Comment + 12s Story Teaser — strictly best-effort!) ---
        boosters, fc_posted = _run_post_publish_boosters(
            ctx, page, ig, media_id, path, tmp, stager, first_comment=first_comment
        )

    return finalize(ctx, page, file_id, item, media_id, auto_posted=auto_posted,
                    autonomous=autonomous, booster_note=boosters,
                    first_comment=first_comment, first_comment_posted=fc_posted)


def _run_post_publish_boosters(ctx: Context, page: PageConfig, ig, media_id: str | None,
                               video_path: str, tmp_dir: str, stager,
                               first_comment: str = "") -> tuple[str, bool]:
    """Best-effort auto first comment + 12s cliffhanger Story teaser. Never raises."""
    done_notes: list[str] = []
    fc_posted = False

    if page.auto_first_comment and media_id and hasattr(ig, "post_comment"):
        msg = ((first_comment or "").strip()
               or page.first_comment_template
               or "75% se pehle naam guess kar liya tha kya? 👇 Agli kahani kis cricketer ki banayein?")
        try:
            cid_c = ig.post_comment(media_id, msg)
            fc_posted = True
            done_notes.append("💬 First comment posted")
            log.info("[%s] posted first comment %s on media %s", page.key, cid_c, media_id)
        except Exception as exc:  # noqa: BLE001
            log.warning("[%s] auto_first_comment failed (non-fatal): %s", page.key, exc)

    if page.auto_story and video_path and os.path.exists(video_path):
        try:
            story_path = os.path.join(tmp_dir, "story_teaser.mp4")
            video.make_story_teaser(video_path, story_path, max_seconds=12.0)
            story_cid = None
            if stager is not None and hasattr(ig, "create_story_url_container"):
                try:
                    with stager(story_path) as s_url:
                        story_cid = ig.create_story_url_container(s_url)
                        ig.wait_until_finished(story_cid, ctx.cfg.publish_poll_interval,
                                               min(ctx.cfg.publish_timeout, 240), sleep=ctx.sleep)
                except Exception as exc:  # noqa: BLE001
                    log.warning("[%s] story url staging failed (%s) – falling back to resumable", page.key, exc)
                    story_cid = None
            if story_cid is None and hasattr(ig, "create_resumable_story_container"):
                story_cid, s_uri = ig.create_resumable_story_container()
                ctx.sleep(3)
                ig.upload(story_cid, story_path, s_uri)
                ig.wait_until_finished(story_cid, ctx.cfg.publish_poll_interval,
                                       min(ctx.cfg.publish_timeout, 240), sleep=ctx.sleep)
            if story_cid:
                s_mid = ig.publish(story_cid)
                done_notes.append("📖 12s Story teaser live")
                log.info("[%s] published 12s Story teaser media_id=%s", page.key, s_mid)
        except Exception as exc:  # noqa: BLE001
            log.warning("[%s] auto_story failed (non-fatal): %s", page.key, exc)

    return " · ".join(done_notes), fc_posted


def finalize(ctx: Context, page: PageConfig, file_id: str, item: dict, media_id: str | None,
             permalink: str = "", auto_posted: bool = False, autonomous: bool = False,
             booster_note: str = "", first_comment: str = "",
             first_comment_posted: bool = False) -> str:
    """Telegram-first finalization: notify immediately, THEN clean up Drive & pre-convert upcoming reels."""
    now = ctx.now_fn()
    link = permalink
    if not link and media_id:
        try:
            link = ctx.ig_factory(page).permalink(media_id)
        except Exception:  # noqa: BLE001
            log.warning("could not fetch permalink", exc_info=True)

    # 1. Mark POSTED & count toward the day the prompt was sent (midnight IST rule)
    post_day = item.get("queued_day") or ctx.local_now().date().isoformat()
    ctx.state.inc_posts(page.key, post_day)
    extra: dict = {"media_id": media_id, "permalink": link}
    if autonomous:
        extra["autonomous"] = True
    elif auto_posted:
        extra.update({
            "auto_posted_at": _iso(now),
            "last_autopost_alert_at": _iso(now),
            "autopost_alerts_sent": 1,
            "autopost_alerts_done": False,
        })
    ctx.state.mark(file_id, POSTED, **extra)
    ctx.save()
    from . import prepare as prep
    prep.discard(file_id)

    # 2. PUSH TELEGRAM MESSAGE FIRST!
    fc_txt = (first_comment or "").strip()
    fc_block = ""
    if fc_txt:
        fc_hdr = "💬 <b>First comment posted:</b>" if first_comment_posted else "💬 <b>First comment (paste manually):</b>"
        fc_block = f"\n\n{fc_hdr}\n<code>{esc(fc_txt)}</code>"
    if autonomous:
        from .growth import format_growth_telegram, update_growth_file
        try:
            snap = update_growth_file(ctx.cfg, page, ctx.ig_factory(page), ctx.drive, ctx.state, post_day)
            msg = format_growth_telegram(
                page.name, item["name"], link, snap,
                first_comment=fc_txt, first_comment_posted=first_comment_posted,
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("[%s] growth meter failed (non-fatal): %s", page.key, exc)
            msg = (
                f"✅ <b>Posted on {esc(page.name)}</b>\n🎬 <code>{esc(item['name'])}</code>"
                + (f"\n🔗 {esc(link)}" if link else "")
                + fc_block
            )
        if booster_note:
            msg += f"\n🚀 {esc(booster_note)}"
        ctx.notify(msg)
    elif auto_posted:
        ctx.edit(item, f"🤖 <b>{esc(page.name)}</b>: auto-posted {esc(item['name'])} (no reply in {ctx.cfg.approval_timeout_minutes}m)")
        ctx.notify(
            f"🤖 <b>Posted without your approval</b> – <b>{esc(page.name)}</b>: {esc(item['name'])}\n"
            f"{esc(link) if link else ''}" + fc_block
        )
    else:
        ctx.edit(item, f"✅ <b>{esc(page.name)}</b>: posted {esc(item['name'])}")
        ctx.notify(f"Posted ✅ <b>{esc(page.name)}</b>: {esc(item['name'])}\n{esc(link) if link else ''}" + fc_block)
    log.info("[%s] posted %s media_id=%s auto=%s autonomous=%s %s", page.key, item["name"], media_id, auto_posted, autonomous, link)

    # 3. Complete background housekeeping AFTER Telegram notification is sent
    if item.get("local_path"):
        log.info("[%s] skipping Drive cleanup for cloud-generated %s", page.key, item["name"])
    else:
        try:
            _move_item(ctx, page, file_id, item, "posted")
        except Exception as exc:  # noqa: BLE001
            ctx.notify(f"⚠️ Posted, but cleaning up {esc(item['name'])} in Drive failed: "
                       f"<code>{esc(str(exc))}</code> – remove it manually.")
    append_posted_log(ctx.cfg.posted_log, page.key, file_id, item["name"], POSTED, link)
    ctx.save()

    # 4. Low-effort pre-conversion: keep up to N upcoming Drive reels H.264-ready
    if ctx.cfg.preconvert_ready > 0 and ctx.cfg.video.get("auto_transcode", True):
        preconvert_upcoming(ctx, page, limit=ctx.cfg.preconvert_ready)
    return "posted"


def preconvert_upcoming(ctx: Context, page: PageConfig, limit: int = 3) -> int:
    """Keep up to `limit` upcoming reels in Drive H.264-ready in place (best-effort, never fails a post)."""
    if not ctx.transcode or not hasattr(ctx.drive, "replace_content"):
        return 0
    ready: list = ctx.state.data.setdefault("ready_h264", [])
    known = ctx.state.known_ids(page.key)
    converted = 0
    try:
        candidates = [f for f in ctx.drive.list_videos(page.folder_id) if f["id"] not in known]
    except Exception:  # noqa: BLE001
        return 0

    ready_count = sum(1 for f in candidates if f["id"] in ready)
    if ready_count >= limit:
        return 0

    for f in candidates:
        if ready_count >= limit:
            break
        fid = f["id"]
        if fid in ready:
            continue
        try:
            with tempfile.TemporaryDirectory() as tmp:
                src = os.path.join(tmp, "in.mp4")
                ctx.drive.download(fid, src)
                info = ctx.probe(src)
                errs = video.validate(info, ctx.cfg.video)
                if not errs:
                    ready.append(fid)
                    ready_count += 1
                    continue
                dst = os.path.join(tmp, "out.mp4")
                ctx.transcode(src, dst)
                if not video.validate(ctx.probe(dst), ctx.cfg.video):
                    ctx.drive.replace_content(fid, dst)
                    ready.append(fid)
                    ready_count += 1
                    converted += 1
                    log.info("[%s] pre-converted upcoming reel %s to H.264", page.key, f["name"])
        except Exception as exc:  # noqa: BLE001
            log.warning("[%s] pre-convert skipped for %s: %s", page.key, f["name"], exc)
    if len(ready) > 200:
        del ready[:-200]
    ctx.save()
    return converted


def _move_item(ctx: Context, page: PageConfig, file_id: str, item: dict, sub: str,
               force_move: bool = False) -> None:
    if not force_move and ctx.cfg.drive_cleanup == "delete" and hasattr(ctx.drive, "delete"):
        ok = ctx.drive.delete(file_id)
        if item.get("txt_id"):
            ctx.drive.delete(item["txt_id"])
        if ok:
            log.info("[%s] deleted %s from Drive (tracked in %s)", page.key, item["name"], ctx.cfg.posted_log)
            return
        log.info("[%s] delete not permitted on %s – falling back to moving into %s/", page.key, item["name"], sub)
    dest = ctx.retry(lambda: ctx.drive.ensure_subfolder(page.folder_id, sub), f"find {sub} folder")
    ctx.retry(lambda: ctx.drive.move(file_id, dest), f"move video to {sub}")
    if item.get("txt_id"):
        ctx.retry(lambda: ctx.drive.move(item["txt_id"], dest), f"move caption to {sub}")


def status_summary(state: State, cfg: Config | None = None) -> str:
    counts: dict[str, int] = {}
    for it in state.items.values():
        counts[it["status"]] = counts.get(it["status"], 0) + 1
    lines = [f"• {k}: {v}" for k, v in sorted(counts.items())] or ["(no items yet)"]
    if cfg is not None:
        day_str = datetime.now(ZoneInfo(cfg.timezone)).date().isoformat()
        lines.append("")
        lines.append("<b>Today's posts:</b>")
        for p in cfg.active_pages.values():
            lines.append(f"• {esc(p.name)} (<code>{esc(p.key)}</code>): {state.posts_today(p.key, day_str)}/{cfg.quota_for(p)}")
    return "📊 <b>Status</b>\n" + "\n".join(lines)


def pending_summary(state: State, cfg: Config) -> str:
    rows = [it for it in state.items.values() if it["status"] in (AWAITING, FAILED, UNCERTAIN)]
    if not rows:
        return "✅ Nothing waiting for approval."
    lines = [f"• {esc(cfg.pages[it['page']].name if it['page'] in cfg.pages else it['page'])}: "
             f"{esc(it['name'])} ({it['status']})" for it in rows[:30]]
    return f"⏳ <b>{len(rows)} pending</b>\n" + "\n".join(lines)


def trends_now(ctx: Context) -> str:
    from .trends import load_trends, run_trends, save_trends
    page_key = ctx.cfg.trends.get("page", next(iter(ctx.cfg.pages)))
    page = ctx.cfg.pages[page_key]
    try:
        page.require("ig_id", "token")
        data = run_trends(ctx.cfg, ctx.ig_factory(page), ctx.telegram,
                          ctx.now_fn(), load_trends())
        save_trends(data)
    except Exception as exc:  # noqa: BLE001
        log.exception("/trends failed")
        ctx.notify(f"⚠️ /trends failed: <code>{esc(str(exc))}</code>")
    return "trends"


def queue_now(ctx: Context, page_filter: str = "") -> str:
    from .queue_job import queue_one
    if page_filter:
        pc = ctx.cfg.pages.get(page_filter)
        if not pc or not pc.enabled:
            ctx.notify(f"⚠️ Page <code>{esc(page_filter)}</code> is not found or disabled.")
            return "unknown_page"
        targets = [pc]
    else:
        targets = list(ctx.cfg.active_pages.values())
    for page in targets:
        try:
            page.require("folder_id")
            queue_one(ctx.cfg, ctx.state, ctx.telegram, ctx.drive, page,
                      now=ctx.local_now(), force=True,
                      on_empty_trends=lambda p=page: _run_trends_safe(ctx, p))
        except Exception as exc:  # noqa: BLE001
            log.exception("[%s] /queue failed", page.key)
            ctx.notify(f"⚠️ /queue failed for {esc(page.name)}: <code>{esc(str(exc))}</code>")
        ctx.save()
    return "queued"


def has_active(state: State, now: datetime | None = None) -> bool:
    """True while a reel is awaiting a tap, in its post-alert window, or failed in the last 30 min
    (failure cards carry Retry/Skip buttons). Old stuck items don't keep the listener alive."""
    now = now or datetime.now(timezone.utc)
    for it in state.items.values():
        st = it.get("status")
        if st == AWAITING:
            return True
        if st == POSTED and it.get("auto_posted_at") and not it.get("autopost_alerts_done"):
            return True
        if st in (FAILED, UNCERTAIN):
            if it.get("autonomous") is True:
                continue
            upd = _parse_iso(it.get("updated_at"))
            if upd and (now - upd) <= timedelta(minutes=30):
                return True
    return False


def has_pending(state: State) -> bool:
    """True if any reel is awaiting a tap OR in its 15-min post-approval alert window."""
    for it in state.items.values():
        if it.get("status") in (AWAITING, FAILED, PUBLISHING, UNCERTAIN):
            return True
        if it.get("status") == POSTED and it.get("auto_posted_at") and not it.get("autopost_alerts_done"):
            return True
    return False


def main() -> int:
    setup_logging()
    cfg = load_config()
    cfg.require("telegram_token", "telegram_user_id", "google_sa_info")
    state = State.load(cfg.state_file)
    ctx = Context(
        cfg=cfg, state=state, telegram=TelegramClient(cfg.telegram_token),
        drive=DriveClient(cfg.google_sa_info),
        ig_factory=lambda p: InstagramClient(p.ig_id, p.token, cfg.graph_version, host=cfg.graph_host),
        save=lambda: state.save(cfg.state_file),
    )
    from . import prepare as prep
    ctx.prepare_videos = prep.tools_available()
    pending_start = has_active(state)
    log.info("poll run (dry_run=%s, offset=%d, active=%s)", cfg.dry_run, state.offset, pending_start)
    # Stay online for the whole approval window (30 min + auto-post alerts) so taps answer in ~1s
    listen = int(os.environ.get("LISTEN_SECONDS", "0") or 0)
    deadline = time.monotonic() + listen
    try:
        process_updates(ctx)
        tick_timers(ctx)
        if not pending_start or not has_active(state):
            log.info("no active pending reels or alerts – exiting immediately")
            return 0
        while time.monotonic() < deadline and has_active(state):
            ctx.seen.clear()
            try:
                process_updates(ctx, long_poll=min(25, max(1, int(deadline - time.monotonic()))))
            except Exception as exc:  # noqa: BLE001
                log.warning("long poll error: %s", exc)
                time.sleep(3)
            tick_timers(ctx)
        if not has_active(state):
            log.info("all pending reels & alerts handled – exiting immediately")
    finally:
        state.save(cfg.state_file)
    return 0


if __name__ == "__main__":
    sys.exit(main())
