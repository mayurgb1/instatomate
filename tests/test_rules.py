from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from src.config import Config, PageConfig
from src.poll_job import Context, has_pending, process_updates, tick_timers
from src.queue_job import queue_one
from src.state import AWAITING, INVALID, POSTED, SKIPPED, UNCERTAIN, State
from src.video import VideoInfo
from tests.test_handlers import GOOD, USER, FakeDrive, FakeIG, FakeTelegram, cb

IST = ZoneInfo("Asia/Kolkata")
T0 = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)


def make_cfg_2pages():
    p1 = PageConfig("page1", "P1", ["09:00"], ig_id="ig1", token="t1", folder_id="root1")
    p2 = PageConfig("page2", "P2", ["09:00"], ig_id="ig2", token="t2", folder_id="root2")
    return Config(
        pages={"page1": p1, "page2": p2},
        telegram_user_id=USER,
        retry_base_delay=0,
        posted_log="",
        drive_cleanup="move",
        preconvert_ready=0,
        trends={"enabled": False},
    )


def test_skip_immediately_sends_next_reel_and_respects_daily_quota():
    cfg = make_cfg_2pages()
    state = State()
    day = T0.astimezone(IST).date().isoformat()
    state.add_awaiting("page1", "f1", "a.mp4", "t1", 1, queued_day=day)
    tg, drive, ig = FakeTelegram([cb(1, "skip:page1:f1")]), FakeDrive(), FakeIG()
    ctx = Context(cfg=cfg, state=state, telegram=tg, drive=drive,
                  ig_factory=lambda p: ig, sleep=lambda s: None, probe=lambda p: GOOD,
                  transcode=None, now_fn=lambda: T0)
    process_updates(ctx)
    assert state.get("f1")["status"] == SKIPPED
    # Next reel f2 was queued IMMEDIATELY on skip!
    assert state.get("f2")["status"] == AWAITING

    # Once 3 posts are done today, skipping does NOT queue another reel
    drive.files.append({"id": "f3", "name": "c.mp4", "size": "1000"})
    drive.parents["f3"] = ["root1"]
    for _ in range(3):
        state.inc_posts("page1", day)
    tg.updates.append(cb(2, "skip:page1:f2"))
    ctx.seen.clear()
    process_updates(ctx)
    assert state.get("f2")["status"] == SKIPPED
    assert state.get("f3") is None


def test_today_first_then_older_reel_then_once_a_day_empty_and_radar():
    cfg = make_cfg_2pages()
    state, tg, drive = State(), FakeTelegram(), FakeDrive()
    now_ist = datetime(2026, 12, 20, 14, 0, tzinfo=IST)
    drive.files = [
        {"id": "old1", "name": "old.mp4", "size": "1000", "createdTime": "2026-12-18T10:00:00Z"},
        {"id": "new1", "name": "new.mp4", "size": "1000", "createdTime": "2026-12-20T06:00:00Z"},
    ]
    drive.parents = {"old1": ["root1"], "new1": ["root1"]}
    radar_calls = []

    # 1. Picks today's new reel FIRST (not marked older reel)
    assert queue_one(cfg, state, tg, drive, cfg.pages["page1"], now=now_ist,
                     on_empty_trends=lambda: radar_calls.append(1))
    assert state.get("new1")["status"] == AWAITING
    assert "older reel" not in tg.sent[-1][0]

    # Mark new1 skipped -> falls back to older reel marked "(older reel)"
    state.mark("new1", SKIPPED)
    assert queue_one(cfg, state, tg, drive, cfg.pages["page1"], now=now_ist,
                     on_empty_trends=lambda: radar_calls.append(1))
    assert state.get("old1")["status"] == AWAITING
    assert "(older reel)" in tg.sent[-1][0]

    # Mark old1 skipped -> queue empty: simple alert ONCE, Trend Radar is NOT fired
    state.mark("old1", SKIPPED)
    assert not queue_one(cfg, state, tg, drive, cfg.pages["page1"], now=now_ist,
                         on_empty_trends=lambda: radar_calls.append(1))
    assert len(radar_calls) == 0 and "no reels left in Drive" in tg.sent[-1][0]

    # Second empty check same day -> silent (no duplicate empty alert or radar spam)
    sent_before = len(tg.sent)
    assert not queue_one(cfg, state, tg, drive, cfg.pages["page1"], now=now_ist,
                         on_empty_trends=lambda: radar_calls.append(1))
    assert len(tg.sent) == sent_before and len(radar_calls) == 0


def test_duplicate_skipped_filename_flagged_not_asked_again():
    cfg = make_cfg_2pages()
    state, tg, drive = State(), FakeTelegram(), FakeDrive()
    state.add_awaiting("page1", "old_id", "same_name.mp4", None, 1)
    state.mark("old_id", SKIPPED)
    drive.files = [{"id": "reupload_id", "name": "same_name.mp4", "size": "1000"}]
    drive.parents = {"reupload_id": ["root1"]}
    assert not queue_one(cfg, state, tg, drive, cfg.pages["page1"],
                         now=datetime(2026, 12, 20, 14, 0, tzinfo=IST), on_empty_trends=lambda: None)
    assert state.get("reupload_id") is None
    assert any("duplicate" in m.lower() for m, _ in tg.sent)


def test_rewrite_capped_at_3_and_keeps_old_caption_on_failure(monkeypatch):
    cfg = make_cfg_2pages()
    cfg.gemini_api_key = "k"
    state = State()
    state.add_awaiting("page1", "f1", "a.mp4", None, 5, caption="Original")
    tg, drive, ig = FakeTelegram(), FakeDrive(), FakeIG()
    ctx = Context(cfg=cfg, state=state, telegram=tg, drive=drive,
                  ig_factory=lambda p: ig, sleep=lambda s: None, probe=lambda p: GOOD, transcode=None)

    monkeypatch.setattr("src.caption.generate_caption", lambda *a, **k: f"Cap {k['angle']}")
    for i in range(1, 5):
        ctx.seen.clear()
        tg.updates = [cb(i, "rewrite:page1:f1")]
        process_updates(ctx)
    assert state.get("f1")["rewrite_count"] == 3
    assert "Max 3 rewrites reached" in tg.answers[-1]

    # Failure keeps old caption untouched
    state.mark("f1", AWAITING, rewrite_count=0, caption="Keep Me")
    monkeypatch.setattr("src.caption.generate_caption", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("api down")))
    ctx.seen.clear()
    tg.updates = [cb(10, "rewrite:page1:f1")]
    process_updates(ctx)
    assert state.get("f1")["caption"] == "Keep Me"


def test_invalid_video_moves_to_invalid_folder_and_offers_next():
    cfg = make_cfg_2pages()
    state = State()
    state.add_awaiting("page1", "f1", "a.mp4", "t1", 5)
    tg, drive, ig = FakeTelegram([cb(1, "post:page1:f1")]), FakeDrive(), FakeIG()
    bad = VideoInfo(size=1000, duration=10, width=1920, height=1080, codec="vp9", format_name="webm")
    ctx = Context(cfg=cfg, state=state, telegram=tg, drive=drive,
                  ig_factory=lambda p: ig, sleep=lambda s: None, probe=lambda p: bad, transcode=None)
    process_updates(ctx)
    assert state.get("f1")["status"] == INVALID
    assert drive.parents["f1"] == ["root1/invalid"]
    assert state.get("f2")["status"] == AWAITING  # immediately offered next reel!


def test_30min_reminders_autopost_and_15min_post_alerts():
    cfg = make_cfg_2pages()
    state = State()
    now_box = [T0]
    state.add_awaiting("page1", "f1", "a.mp4", "t1", 5, queued_day="2026-12-20")
    state.items["f1"]["queued_at"] = T0.isoformat(timespec="seconds")
    tg, drive, ig = FakeTelegram(), FakeDrive(), FakeIG()
    ctx = Context(cfg=cfg, state=state, telegram=tg, drive=drive,
                  ig_factory=lambda p: ig, sleep=lambda s: None, probe=lambda p: GOOD,
                  transcode=None, now_fn=lambda: now_box[0])

    # +5 min -> reminder #1
    now_box[0] = T0 + timedelta(minutes=5)
    assert tick_timers(ctx) == ["remind:f1"]
    assert "Reminder" in tg.sent[-1][0]

    # +7 min -> too soon for next 5-min reminder
    now_box[0] = T0 + timedelta(minutes=7)
    assert tick_timers(ctx) == []

    # +30 min -> auto-posts without approval!
    now_box[0] = T0 + timedelta(minutes=30)
    res = tick_timers(ctx)
    assert res == ["autopost:f1:posted"]
    assert state.get("f1")["status"] == POSTED
    assert "Posted without your approval" in tg.sent[-1][0]
    assert has_pending(state)  # stays active during 15-min alert window!

    # +34 min (+4m after auto-post) -> alert #2
    now_box[0] = T0 + timedelta(minutes=34)
    assert tick_timers(ctx) == ["autopost_alert:f1:2"]

    # +46 min (>15m after auto-post) -> alerts done, poll can exit!
    now_box[0] = T0 + timedelta(minutes=46)
    assert tick_timers(ctx) == ["autopost_alerts_done:f1"]
    assert not has_pending(state)


def test_uncertain_publish_and_recent_post_dedup():
    class FlakyPublishIG(FakeIG):
        def __init__(self, recent=None):
            super().__init__()
            self._recent = recent or []

        def publish(self, cid):
            raise RuntimeError("socket timeout during media_publish")

        def recent_media(self, limit=6):
            return self._recent

    # Case 1: publish times out and recent_media has no match -> UNCERTAIN (not blind retry)
    cfg = make_cfg_2pages()
    state = State()
    state.add_awaiting("page1", "f1", "a.mp4", "t1", 5)
    tg, drive, ig = FakeTelegram([cb(1, "post:page1:f1")]), FakeDrive(), FlakyPublishIG()
    ctx = Context(cfg=cfg, state=state, telegram=tg, drive=drive,
                  ig_factory=lambda p: ig, sleep=lambda s: None, probe=lambda p: GOOD,
                  transcode=None, now_fn=lambda: T0)
    process_updates(ctx)
    assert state.get("f1")["status"] == UNCERTAIN
    assert any("UNCERTAIN" in m for m, _ in tg.sent)

    # Case 2: on retry, recent_media shows the post IS live -> finalizes without re-uploading!
    ig._recent = [{"id": "m_live", "caption": "Hello #reel", "permalink": "https://ig/live",
                   "timestamp": T0.isoformat()}]
    ctx.seen.clear()
    tg.updates.append(cb(2, "post:page1:f1"))
    process_updates(ctx)
    assert state.get("f1")["status"] == POSTED
    assert state.get("f1")["media_id"] == "m_live"


def test_telegram_notified_before_drive_move():
    events = []
    cfg = make_cfg_2pages()
    state = State()
    state.add_awaiting("page1", "f1", "a.mp4", "t1", 5)

    class OrderedTG(FakeTelegram):
        def send_message(self, chat_id, text, buttons=None):
            if text.startswith("Posted"):
                events.append("telegram_posted")
            return super().send_message(chat_id, text, buttons)

    class OrderedDrive(FakeDrive):
        def move(self, fid, dest):
            events.append("drive_move")
            super().move(fid, dest)

    tg, drive, ig = OrderedTG([cb(1, "post:page1:f1")]), OrderedDrive(), FakeIG()
    ctx = Context(cfg=cfg, state=state, telegram=tg, drive=drive,
                  ig_factory=lambda p: ig, sleep=lambda s: None, probe=lambda p: GOOD, transcode=None)
    process_updates(ctx)
    assert events[0] == "telegram_posted" and "drive_move" in events[1:]
