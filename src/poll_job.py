"""Workflow "poll": process Telegram button taps (Post / Skip).

Usage: python -m src.poll_job
"""
from __future__ import annotations

import logging
import os
import sys
import tempfile
import time
from dataclasses import dataclass, field
from typing import Callable

from . import video
from .config import Config, PageConfig, load_config
from .drive import DriveClient
from .instagram import ContainerError, InstagramClient
from .log import setup_logging
from .retry import PermanentError, with_retry
from .state import (AWAITING, DRY_RUN_OK, FAILED, INVALID, POSTED, PUBLISHING, SKIPPED,
                    TERMINAL, State)
from .telegram import TelegramClient, esc, parse_callback

log = logging.getLogger("poll")


class QuotaExceeded(PermanentError):
    pass


class ValidationFailed(PermanentError):
    pass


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
    save: Callable[[], None] = lambda: None
    seen: set = field(default_factory=set)

    def retry(self, fn, what):
        return with_retry(fn, attempts=self.cfg.retry_attempts,
                          base_delay=self.cfg.retry_base_delay, what=what, sleep=self.sleep)

    def notify(self, text: str) -> None:
        try:
            self.telegram.send_message(self.cfg.telegram_user_id, text)
        except Exception:  # noqa: BLE001
            log.exception("failed to send Telegram notification")

    def edit(self, item: dict, text: str) -> None:
        if item.get("message_id"):
            self.telegram.edit_message_text(self.cfg.telegram_user_id, item["message_id"], text)


# ---------------------------------------------------------------- entry points
def process_updates(ctx: Context, long_poll: int = 0) -> int:
    updates = ctx.telegram.get_updates(offset=ctx.state.offset, timeout=long_poll) if long_poll \
        else ctx.telegram.get_updates(offset=ctx.state.offset)
    log.info("received %d update(s)", len(updates))
    for upd in updates:
        # advance offset first: a poisoned update must never block the queue
        ctx.state.offset = upd["update_id"] + 1
        try:
            handle_update(upd, ctx)
        except Exception as exc:  # noqa: BLE001
            log.exception("unhandled error for update %s", upd.get("update_id"))
            ctx.notify(f"⚠️ Internal error: <code>{esc(str(exc))}</code>")
        ctx.save()
    return len(updates)


def handle_update(upd: dict, ctx: Context) -> str:
    cb = upd.get("callback_query")
    msg = upd.get("message")
    sender = (cb or msg or {}).get("from", {}).get("id")
    if sender != ctx.cfg.telegram_user_id:
        log.warning("ignoring update %s from unauthorized user %s", upd.get("update_id"), sender)
        return "unauthorized"
    if msg:
        cmd = (msg.get("text") or "").strip().split("@")[0].split()[:1]
        cmd = cmd[0].lower() if cmd else ""
        if cmd == "/status":
            ctx.notify(status_summary(ctx.state))
            return "status"
        if cmd == "/pending":
            ctx.notify(pending_summary(ctx.state, ctx.cfg))
            return "pending"
        if cmd == "/queue":
            return queue_now(ctx)
        if cmd in ("/help", "/start"):
            ctx.notify("Commands:\n/status – counts per status\n/pending – reels awaiting your tap\n"
                       "/queue – queue the next reel for every page now")
            return "help"
        return "ignored"
    if not cb:
        return "ignored"

    parsed = parse_callback(cb.get("data", ""))
    if not parsed:
        ctx.telegram.answer_callback(cb["id"], "Unknown action")
        return "bad_callback"
    action, page_key, file_id = parsed

    if (action, file_id) in ctx.seen:  # duplicate tap within this batch
        ctx.telegram.answer_callback(cb["id"], "Already handled")
        return "duplicate"
    ctx.seen.add((action, file_id))

    item = ctx.state.get(file_id)
    page = ctx.cfg.pages.get(page_key)
    if not item or not page or item["page"] != page_key:
        ctx.telegram.answer_callback(cb["id"], "Unknown or expired item")
        return "unknown_item"
    if action == "skip":
        return handle_skip(ctx, cb, page, file_id, item)
    return handle_post(ctx, cb, page, file_id, item)


# ---------------------------------------------------------------- skip
def handle_skip(ctx: Context, cb: dict, page: PageConfig, file_id: str, item: dict) -> str:
    if not ctx.state.can_skip(file_id):
        ctx.telegram.answer_callback(cb["id"], f"Already {item['status']}")
        return "duplicate"
    ctx.telegram.answer_callback(cb["id"], "Skipping…")
    try:
        _move_item(ctx, page, file_id, item, "skipped")
    except Exception as exc:  # noqa: BLE001
        log.exception("skip failed")
        ctx.notify(f"❌ Could not move <b>{esc(item['name'])}</b> to skipped:\n<code>{esc(str(exc))}</code>")
        return "error"
    ctx.state.mark(file_id, SKIPPED)
    ctx.edit(item, f"⏭ <b>{esc(page.name)}</b>: skipped {esc(item['name'])}")
    log.info("[%s] skipped %s", page.key, item["name"])
    return "skipped"


# ---------------------------------------------------------------- post
def handle_post(ctx: Context, cb: dict, page: PageConfig, file_id: str, item: dict) -> str:
    if item["status"] in TERMINAL or not ctx.state.begin_publish(file_id):
        ctx.telegram.answer_callback(cb["id"], f"Already {item['status']}")
        return "duplicate"
    ctx.save()
    ctx.telegram.answer_callback(cb["id"], "Dry run…" if ctx.cfg.dry_run else "Publishing…")
    try:
        return publish_item(ctx, page, file_id, item)
    except QuotaExceeded as exc:
        ctx.state.mark(file_id, AWAITING, error=str(exc))
        ctx.notify(f"⏳ <b>{esc(page.name)}</b>: {esc(str(exc))}\nTap ✅ Post again later.")
        return "quota"
    except ValidationFailed as exc:
        ctx.state.mark(file_id, INVALID, error=str(exc))
        ctx.edit(item, f"🚫 <b>{esc(page.name)}</b>: {esc(item['name'])} is invalid")
        ctx.notify(f"🚫 <b>{esc(item['name'])}</b> failed validation:\n{esc(str(exc))}\n"
                   f"Fix the file and re-upload it to Drive under a new name.")
        return "invalid"
    except Exception as exc:  # noqa: BLE001
        log.exception("publish failed")
        ctx.state.mark(file_id, FAILED, error=str(exc))
        ctx.notify(f"❌ <b>{esc(page.name)}</b>: publishing {esc(item['name'])} failed:\n"
                   f"<code>{esc(str(exc))[:1500]}</code>\nTap ✅ Post on the original message to retry.")
        return "failed"


def publish_item(ctx: Context, page: PageConfig, file_id: str, item: dict) -> str:
    page.require("ig_id", "token", "folder_id")
    ig = ctx.ig_factory(page)
    drive = ctx.drive

    # --- idempotency guards: never publish the same file twice ---
    cid = item.get("container_id")
    if cid and not ctx.cfg.dry_run:
        st = ctx.retry(lambda: ig.container_status(cid), "check container status")
        if st.startswith("PUBLISHED"):
            log.warning("container %s already PUBLISHED – finalizing without re-posting", cid)
            return finalize(ctx, page, file_id, item, item.get("media_id"))
    posted_folder = ctx.retry(lambda: drive.ensure_subfolder(page.folder_id, "posted"), "find posted folder")
    if posted_folder in ctx.retry(lambda: drive.get_parents(file_id), "read file parents"):
        log.warning("%s is already in posted/ – marking as posted", item["name"])
        return finalize(ctx, page, file_id, item, item.get("media_id"))

    if item.get("txt_id"):
        caption = ctx.retry(lambda: drive.read_text(item["txt_id"]), "read caption")
    else:
        caption = item.get("caption") or ""
    errs = video.validate_caption(caption, ctx.cfg.video)

    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "reel.mp4")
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
            ctx.state.mark(file_id, DRY_RUN_OK)
            ctx.notify(f"🧪 DRY RUN – <b>{esc(page.name)}</b>: {esc(item['name'])} is valid "
                       f"({esc(info.summary())}) and would be published now. Nothing was posted.")
            return "dry_run"

        used, total = ctx.retry(ig.publishing_limit, "check publishing limit")
        log.info("[%s] publishing quota %d/%d", page.key, used, total)
        if used >= total:
            raise QuotaExceeded(f"publishing limit reached ({used}/{total} in last 24h)")

        def create_upload_wait() -> str:
            new_cid, uri = ig.create_resumable_container(caption)
            ctx.state.mark(file_id, PUBLISHING, container_id=new_cid)
            ctx.save()
            ctx.sleep(5)  # Meta's upload endpoint often rejects bytes sent right after container creation
            ig.upload(new_cid, path, uri)
            ig.wait_until_finished(new_cid, ctx.cfg.publish_poll_interval,
                                   ctx.cfg.publish_timeout, sleep=ctx.sleep)
            return new_cid

        cid = ctx.retry(create_upload_wait, "create/upload reel container")

    def do_publish() -> str:
        try:
            return ig.publish(cid)
        except Exception:
            # the publish may have succeeded even though the response failed
            if ig.container_status(cid).startswith("PUBLISHED"):
                return ""
            raise

    media_id = ctx.retry(do_publish, "media_publish")
    ctx.state.mark(file_id, PUBLISHING, media_id=media_id)
    ctx.save()
    return finalize(ctx, page, file_id, item, media_id)


def finalize(ctx: Context, page: PageConfig, file_id: str, item: dict, media_id: str | None) -> str:
    ctx.state.mark(file_id, POSTED, media_id=media_id)
    ctx.save()
    link = ""
    if media_id:
        try:
            link = ctx.ig_factory(page).permalink(media_id)
        except Exception:  # noqa: BLE001
            log.warning("could not fetch permalink", exc_info=True)
    try:
        _move_item(ctx, page, file_id, item, "posted")
    except Exception as exc:  # noqa: BLE001
        ctx.notify(f"⚠️ Posted, but moving {esc(item['name'])} to posted/ failed: "
                   f"<code>{esc(str(exc))}</code> – move it manually.")
    ctx.edit(item, f"✅ <b>{esc(page.name)}</b>: posted {esc(item['name'])}")
    ctx.notify(f"Posted ✅ <b>{esc(page.name)}</b>: {esc(item['name'])}\n{esc(link) if link else ''}")
    log.info("[%s] posted %s media_id=%s %s", page.key, item["name"], media_id, link)
    return "posted"


def _move_item(ctx: Context, page: PageConfig, file_id: str, item: dict, sub: str) -> None:
    dest = ctx.retry(lambda: ctx.drive.ensure_subfolder(page.folder_id, sub), f"find {sub} folder")
    ctx.retry(lambda: ctx.drive.move(file_id, dest), f"move video to {sub}")
    if item.get("txt_id"):
        ctx.retry(lambda: ctx.drive.move(item["txt_id"], dest), f"move caption to {sub}")


def status_summary(state: State) -> str:
    counts: dict[str, int] = {}
    for it in state.items.values():
        counts[it["status"]] = counts.get(it["status"], 0) + 1
    lines = [f"• {k}: {v}" for k, v in sorted(counts.items())] or ["(no items yet)"]
    return "📊 <b>Status</b>\n" + "\n".join(lines)


def pending_summary(state: State, cfg: Config) -> str:
    rows = [it for it in state.items.values() if it["status"] in (AWAITING, FAILED)]
    if not rows:
        return "✅ Nothing waiting for approval."
    lines = [f"• {esc(cfg.pages[it['page']].name if it['page'] in cfg.pages else it['page'])}: "
             f"{esc(it['name'])} ({it['status']})" for it in rows[:30]]
    return f"⏳ <b>{len(rows)} pending</b>\n" + "\n".join(lines)


def queue_now(ctx: Context) -> str:
    from .queue_job import queue_one  # local import avoids a cycle
    for page in ctx.cfg.pages.values():
        try:
            page.require("folder_id")
            queue_one(ctx.cfg, ctx.state, ctx.telegram, ctx.drive, page)
        except Exception as exc:  # noqa: BLE001
            log.exception("[%s] /queue failed", page.key)
            ctx.notify(f"⚠️ /queue failed for {esc(page.name)}: <code>{esc(str(exc))}</code>")
        ctx.save()
    return "queued"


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
    log.info("poll run (dry_run=%s, offset=%d)", cfg.dry_run, state.offset)
    # Stay connected for LISTEN_SECONDS using Telegram long polling, so taps are
    # handled within ~1s instead of waiting for the next scheduled run.
    listen = int(os.environ.get("LISTEN_SECONDS", "0") or 0)
    deadline = time.monotonic() + listen
    try:
        process_updates(ctx)
        while time.monotonic() < deadline:
            ctx.seen.clear()
            try:
                process_updates(ctx, long_poll=min(25, max(1, int(deadline - time.monotonic()))))
            except Exception as exc:  # noqa: BLE001 – transient network errors
                log.warning("long poll error: %s", exc)
                time.sleep(3)
    finally:
        state.save(cfg.state_file)
    return 0


if __name__ == "__main__":
    sys.exit(main())
