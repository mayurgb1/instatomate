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
import uuid
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from .caption import generate_caption
from .config import Config, PageConfig, load_config
from .drive import DriveClient
from .log import setup_logging
from .state import State, due_slots, load_posted_log
from .telegram import TelegramClient, approval_keyboard, esc

log = logging.getLogger("queue")


def trend_context(cfg: Config, page: PageConfig | None = None) -> dict:
    """Pull live winning hashtags, opening hooks, and SEO keywords from trends.json
    (only for pages opted into Trend Radar via `use_trends: true`).
    Non-trend pages still inherit their own winning hooks from growth.json."""
    if page is not None and not page.use_trends:
        from .growth import growth_hooks_for_page
        hooks = growth_hooks_for_page(cfg, page.key)
        return {"top_hooks": hooks} if hooks else {}
    if not cfg.trends.get("use_in_captions", True):
        return {}
    try:
        from .trends import load_trends
        d = load_trends()
        pb = d.get("ai_playbook") or {}
        own_hooks = [w["hook"] for w in (d.get("own_winners") or [])[:3] if w.get("hook")]
        return {
            "trending_hashtags": d.get("suggested_hashtags", []),
            "top_hooks": own_hooks + (pb.get("hook_templates") or []) + (d.get("top_hooks") or []),
            "seo_keywords": pb.get("seo_keywords") or [],
        }
    except Exception:  # noqa: BLE001
        return {}


def _page_near_slot(times: list[str], now: datetime, window_minutes: int = 25) -> bool:
    """True if `now` (local) is within ±window_minutes of any configured HH:MM slot (midnight-safe)."""
    now_min = now.hour * 60 + now.minute
    for t in times:
        try:
            h, m = map(int, t.split(":"))
        except (ValueError, AttributeError):
            continue
        diff = abs(now_min - (h * 60 + m))
        if min(diff, 1440 - diff) <= window_minutes:
            return True
    return False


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
    prepare_video: bool = False,
    ig_factory=None,
) -> bool:
    tz = ZoneInfo(cfg.timezone)
    now = now or datetime.now(tz)
    day_str = now.date().isoformat()

    if not force:
        quota = cfg.quota_for(page)
        if state.posts_today(page.key, day_str) >= quota:
            log.info("[%s] daily post quota (%d) already met for %s", page.key, quota, day_str)
            return False
        if state.prompts_today(page.key, day_str) >= cfg.max_prompts_per_day:
            log.info("[%s] daily prompt cap (%d) reached for %s", page.key, cfg.max_prompts_per_day, day_str)
            return False
        if state.has_open_prompt(page.key):
            log.info("[%s] an approval prompt is already open; skipping new prompt", page.key)
            return False

    known_ids = state.known_ids(page.key)
    known_names = state.known_names(page.key)
    logged_ids, logged_names = load_posted_log(cfg.posted_log, page=page.key)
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
        allow_cloud = os.environ.get("ALLOW_CLOUD_FALLBACK", "").strip().lower() in ("1", "true", "yes")
        cf_acc = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
        cf_tok = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
        if allow_cloud and page.auto_publish and cf_acc and cf_tok and cfg.gemini_api_key:
            log.info("[%s] Drive queue empty – triggering Cloud Studio self-healing production", page.key)
            try:
                from tools.puppet_reel.cloud_produce import produce_one_cloud_reel
                from .instagram import InstagramClient
                from .poll_job import Context, _run_publish_guarded

                with tempfile.TemporaryDirectory(prefix="cloud_reel_") as ctmp:
                    res = produce_one_cloud_reel(ctmp, page_key=page.key)
                    fid = f"cloud_ep{int(res['episode']):02d}_{uuid.uuid4().hex[:8]}"
                    state.add_awaiting(
                        page.key, fid, res["filename"], None, None,
                        caption=res.get("caption_text") or None,
                        queued_day=day_str,
                    )
                    state.begin_publish(fid)
                    state.mark(fid, "publishing", autonomous=True, local_path=res["mp4_path"])
                    factory = ig_factory or (lambda p: InstagramClient(p.ig_id, p.token, cfg.graph_version, host=cfg.graph_host))
                    ctx = Context(
                        cfg=cfg, state=state, telegram=tg, drive=drive,
                        ig_factory=factory,
                        save=lambda: state.save(cfg.state_file),
                        prepare_videos=prepare_video,
                    )
                    out = _run_publish_guarded(ctx, page, fid, state.get(fid), autonomous=True)
                    log.info("[%s] cloud self-healing publish %s -> %s", page.key, res["filename"], out)
                    return out in ("posted", "dry_run")
            except Exception as exc:  # noqa: BLE001
                log.exception("[%s] cloud self-healing production failed", page.key)
                tg.send_message(
                    cfg.telegram_user_id,
                    f"⚠️ <b>{esc(page.name)}</b>: Drive queue empty and cloud reel creation failed:\n"
                    f"<code>{esc(str(exc))[:600]}</code>",
                )
                return False

        log.info("[%s] no pending reels in Drive folder", page.key)
        if force or not state.empty_alerted_today(page.key, day_str):
            tg.send_message(
                cfg.telegram_user_id,
                f"📭 <b>{esc(page.name)}</b>: no reels left in Drive to post.\n"
                "Add more reels to the Drive folder and the next slot will pick them up.",
            )
            state.mark_empty_alerted(page.key, day_str)
        return False

    if page.auto_publish:
        # Autonomous episodic channels strictly follow filename order (04_ before 05_ before 20_)
        # so pre-converted H.264 cache or upload date never jumps a later episode ahead.
        pool, is_older = pending, False
        pool_sorted = sorted(pool, key=lambda x: (x.get("name") or "").lower())
    else:
        # Prefer today's new uploads first; fall back to earlier leftovers marked "(older reel)"
        today_vids = [f for f in pending if _file_local_day(f, tz) == day_str]
        older_vids = [f for f in pending if _file_local_day(f, tz) != day_str]
        ready_set = set(state.data.get("ready_h264", []))

        if today_vids:
            pool, is_older = today_vids, False
        else:
            pool, is_older = older_vids, bool(any(f.get("createdTime") for f in older_vids))

        # Prefer already H.264-ready files first, then deterministic filename order (01_ before 02_)
        pool_sorted = sorted(pool, key=lambda x: (0 if x["id"] in ready_set else 1, (x.get("name") or "").lower()))
    f = pool_sorted[0]

    txt_id, caption = drive.find_caption(page.folder_id, f["name"])
    ai_note = ""
    need_ai = not caption and bool(cfg.gemini_api_key)
    ready_note = ""
    prepared = False
    if need_ai or prepare_video:
        from . import prepare as prep
        with tempfile.TemporaryDirectory() as tmp:
            vpath = os.path.join(tmp, "reel.mp4")
            try:
                drive.download(f["id"], vpath)
            except Exception as exc:  # noqa: BLE001
                log.warning("[%s] download failed for %s: %s", page.key, f["name"], exc)
                vpath = ""
            if vpath and need_ai:
                try:
                    tc = trend_context(cfg, page)
                    caption = generate_caption(
                        vpath, cfg.gemini_api_key,
                        model=cfg.caption_model,
                        page_name=page.name,
                        niche=page.niche,
                        language=page.language,
                        cta_style=page.cta_style,
                        seed_hashtags=page.seed_hashtags,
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
            if vpath and prepare_video:
                ready, summary = prep.prepare(
                    vpath, f["id"], cfg.video,
                    auto_transcode=cfg.video.get("auto_transcode", True))
                prepared = ready is not None
                ready_note = (f"\n🎞 <b>Video ready:</b> {esc(summary)}" if prepared
                              else f"\n⚠️ <b>Video check:</b> {esc(summary)}")
                log.info("[%s] prepared %s: %s (%s)", page.key, f["name"], prepared, summary)

    if page.auto_publish:
        from .instagram import InstagramClient
        from .poll_job import Context, _run_publish_guarded

        state.add_awaiting(
            page.key, f["id"], f["name"], txt_id, None,
            caption=caption if (not txt_id and caption) else None,
            queued_day=day_str,
        )
        state.begin_publish(f["id"])
        state.mark(f["id"], "publishing", autonomous=True)
        factory = ig_factory or (lambda p: InstagramClient(p.ig_id, p.token, cfg.graph_version, host=cfg.graph_host))
        ctx = Context(
            cfg=cfg, state=state, telegram=tg, drive=drive,
            ig_factory=factory,
            save=lambda: state.save(cfg.state_file),
            prepare_videos=prepare_video,
        )
        res = _run_publish_guarded(ctx, page, f["id"], state.get(f["id"]), autonomous=True)
        log.info("[%s] autonomous publish %s (%s) -> %s", page.key, f["name"], f["id"], res)
        return res in ("posted", "dry_run")

    size_mb = int(f.get("size", 0)) / 1_048_576
    text = format_approval_text(cfg, page, f["name"], f["id"], caption, size_mb, ai_note, older=is_older)
    text += ready_note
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
              save=lambda: None, on_empty_trends=None, now_mode: bool = False,
              prepare_video: bool = False, page_filter: str | None = None) -> int:
    """force: always offer a reel. now_mode: the trigger itself IS the slot (cron-job.org is the
    only clock) – offer a reel now, still respecting daily quota and one-open-card.
    page_filter: optional page key (e.g. 'page2') to target a single page."""
    queued, errors = 0, 0
    if page_filter:
        pc = cfg.pages.get(page_filter)
        if pc is None:
            log.error("unknown page filter %r (configured: %s)", page_filter, ", ".join(cfg.pages))
            return 1
        if not pc.enabled:
            log.warning("page '%s' is disabled in config.yaml; skipping", page_filter)
            return 0
        target_pages = [pc]
    else:
        target_pages = list(cfg.active_pages.values())
        # Smart slot routing when multiple pages share one generic cron URL without explicit `page` input
        if now_mode and len(target_pages) > 1:
            matched = [p for p in target_pages if _page_near_slot(p.times, now, window_minutes=25)]
            if matched:
                log.info("smart slot routing at %s matched page(s): %s",
                         now.strftime("%H:%M"), ", ".join(p.key for p in matched))
                target_pages = matched

    for page in target_pages:
        try:
            page.require("folder_id")
            if force:
                queued += queue_one(cfg, state, tg, drive, page, now=now, force=True,
                                    on_empty_trends=on_empty_trends, prepare_video=prepare_video)
                save()
                continue
            if now_mode:
                day_str = now.date().isoformat()
                key = f"{day_str} {now:%H:%M}"
                quota = cfg.quota_for(page)
                log.info("[%s] slot %s triggered by scheduler", page.key, key)
                if state.posts_today(page.key, day_str) >= quota:
                    if page.auto_publish:
                        log.info("[%s] daily goal reached (%d/%d) – skipping %s slot silently",
                                 page.key, quota, quota, now.strftime("%H:%M"))
                    else:
                        tg.send_message(cfg.telegram_user_id,
                                        f"✅ <b>{esc(page.name)}</b>: daily goal reached "
                                        f"({quota}/{quota}) – skipping the {now:%H:%M} slot.")
                elif state.has_open_prompt(page.key):
                    tg.send_message(cfg.telegram_user_id,
                                    f"⏳ <b>{esc(page.name)}</b>: {now:%H:%M} slot skipped – a reel is "
                                    "still waiting for your tap (✅ Post / ❌ Skip).")
                else:
                    queued += queue_one(cfg, state, tg, drive, page, now=now, force=False,
                                        on_empty_trends=on_empty_trends, prepare_video=prepare_video)
                state.mark_slot(page.key, key)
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
    ap.add_argument("--now", action="store_true", help="this trigger is the slot (cron-job.org clock)")
    ap.add_argument("--page", default="", help="target a single page key (e.g. page2)")
    args = ap.parse_args(argv)
    cfg = load_config()
    cfg.require("telegram_token", "telegram_user_id", "google_sa_info")
    state = State.load(cfg.state_file)
    tg = TelegramClient(cfg.telegram_token)
    drive = DriveClient(cfg.google_sa_info)
    now = datetime.now(ZoneInfo(cfg.timezone))
    log.info("queue run at %s (dry_run=%s, page=%s)",
             now.isoformat(timespec="minutes"), cfg.dry_run, args.page or "auto")
    try:
        from . import prepare as prep
        do_prepare = prep.tools_available()
        if not do_prepare:
            log.info("ffprobe not available – video will be prepared at Post time instead")
        errors = run_queue(cfg, state, tg, drive, now, args.force,
                           save=lambda: state.save(cfg.state_file),
                           now_mode=args.now, prepare_video=do_prepare,
                           page_filter=args.page.strip() or None)
    finally:
        state.save(cfg.state_file)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
