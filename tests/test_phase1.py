"""Phase 1 flow: prepare-before-card, publish from prepared file, scheduler 'now' mode."""
import os
from datetime import datetime
from zoneinfo import ZoneInfo

import src.prepare as prep
from src.poll_job import Context, process_updates
from src.queue_job import run_queue
from src.state import AWAITING, POSTED, State
from src.video import VideoInfo
from tests.test_handlers import GOOD, FakeDrive, FakeIG, FakeTelegram, cb, make_cfg

IST = ZoneInfo("Asia/Kolkata")
BAD = VideoInfo(size=1000, duration=10, width=1080, height=1920, codec="vp9", format_name="webm")


def test_prepare_keeps_valid_file_and_converts_invalid(tmp_path, monkeypatch):
    monkeypatch.setattr(prep, "PREP_DIR", str(tmp_path / "prep"))
    src = tmp_path / "a.mp4"
    src.write_bytes(b"ok")
    path, summary = prep.prepare(str(src), "f1", {}, probe=lambda p: GOOD, transcode=None)
    assert path == prep.prepared_path("f1") and os.path.exists(path) and "1080x1920" in summary

    src2 = tmp_path / "b.mp4"
    src2.write_bytes(b"vp9")
    calls = []

    def fake_transcode(s, d):
        calls.append(s)
        open(d, "wb").write(b"h264")

    probes = iter([BAD, GOOD])
    rules = {"allowed_codecs": ["h264"]}
    path2, summary2 = prep.prepare(str(src2), "f2", rules, probe=lambda p: next(probes), transcode=fake_transcode)
    assert path2 and calls and "converted" in summary2


def test_post_uses_prepared_file_without_download(tmp_path, monkeypatch):
    monkeypatch.setattr(prep, "PREP_DIR", str(tmp_path / "prep"))
    os.makedirs(prep.PREP_DIR)
    open(prep.prepared_path("f1"), "wb").write(b"ready")

    cfg = make_cfg()
    state = State()
    state.add_awaiting("page1", "f1", "a.mp4", "t1", 5)
    drive, ig = FakeDrive(), FakeIG()
    downloads = []
    drive.download = lambda fid, path: downloads.append(fid)
    tg = FakeTelegram([cb(1, "post:page1:f1")])
    ctx = Context(cfg=cfg, state=state, telegram=tg, drive=drive, ig_factory=lambda p: ig,
                  sleep=lambda s: None, probe=lambda p: GOOD, transcode=None)
    process_updates(ctx)
    assert state.get("f1")["status"] == POSTED
    assert downloads == []                       # went straight to Instagram
    assert not os.path.exists(prep.prepared_path("f1"))   # cleaned up after posting


def test_now_mode_posts_at_any_trigger_time_but_respects_open_card_and_quota():
    cfg = make_cfg()
    cfg.pages["page1"].times = ["09:00"]         # trigger time does NOT match config
    state, tg, drive = State(), FakeTelegram(), FakeDrive()
    now = datetime(2026, 12, 22, 17, 5, tzinfo=IST)
    run_queue(cfg, state, tg, drive, now, now_mode=True)
    assert state.get("f1")["status"] == AWAITING          # 17:05 trigger still queued a reel

    # Second trigger while the card is open -> clear message, no second card
    run_queue(cfg, state, tg, drive, now.replace(minute=40), now_mode=True)
    assert "still waiting for your tap" in tg.sent[-1][0]
    assert state.get("f2") is None

    # Daily goal reached -> clear message
    state.mark("f1", POSTED)
    state.data.setdefault("daily", {}).setdefault("page1", {})["2026-12-22"] = {"posts": 5, "prompts": 1}
    cfg.daily_post_quota = 5
    run_queue(cfg, state, tg, drive, now.replace(hour=19), now_mode=True)
    assert "daily goal reached" in tg.sent[-1][0]
