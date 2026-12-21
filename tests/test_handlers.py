from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from src.config import Config, PageConfig
from src.poll_job import Context, process_updates
from src.queue_job import run_queue
from src.state import AWAITING, DRY_RUN_OK, FAILED, INVALID, POSTED, SKIPPED, State
from src.telegram import approval_keyboard, parse_callback
from src.video import VideoInfo

USER = 111


class FakeTelegram:
    def __init__(self, updates=None):
        self.updates = updates or []
        self.sent, self.answers, self.edits = [], [], []

    def get_updates(self, offset):
        return [u for u in self.updates if u["update_id"] >= offset]

    def send_message(self, chat_id, text, buttons=None):
        self.sent.append((text, buttons))
        return len(self.sent)

    def answer_callback(self, cid, text=""):
        self.answers.append(text)

    def edit_message_text(self, chat_id, mid, text, buttons=None):
        self.edits.append((text, buttons) if buttons is not None else text)


class FakeDrive:
    def __init__(self):
        self.parents = {"f1": ["root1"], "t1": ["root1"], "f2": ["root1"]}
        self.files = [{"id": "f1", "name": "a.mp4", "size": "1000"},
                      {"id": "f2", "name": "b.mp4", "size": "1000"}]

    def list_videos(self, folder):
        return [f for f in self.files if "root1" in self.parents[f["id"]]]

    def find_caption(self, folder, name):
        return ("t1", "Hello #reel") if name == "a.mp4" else (None, "")

    def read_text(self, fid):
        return "Hello #reel"

    def download(self, fid, path):
        open(path, "wb").write(b"x")

    def ensure_subfolder(self, parent, name):
        return f"{parent}/{name}"

    def get_parents(self, fid):
        return self.parents[fid]

    def move(self, fid, dest):
        self.parents[fid] = [dest]


class FakeIG:
    def __init__(self, fail_upload=0, quota=(0, 100)):
        self.published, self.fail_upload, self.quota = [], fail_upload, quota
        self.containers = {}

    def publishing_limit(self):
        return self.quota

    def create_resumable_container(self, caption):
        cid = f"c{len(self.containers) + 1}"
        self.containers[cid] = "IN_PROGRESS"
        return cid, None

    def upload(self, cid, path, uri=None):
        if self.fail_upload:
            self.fail_upload -= 1
            raise RuntimeError("boom")
        self.containers[cid] = "FINISHED"

    def wait_until_finished(self, cid, *a, **k):
        pass

    def container_status(self, cid):
        return self.containers.get(cid, "EXPIRED")

    def publish(self, cid):
        self.containers[cid] = "PUBLISHED"
        self.published.append(cid)
        return "m" + cid

    def permalink(self, mid):
        return f"https://instagram.com/reel/{mid}"


GOOD = VideoInfo(size=1000, duration=10, width=1080, height=1920, codec="h264",
                 format_name="mov,mp4,m4a,3gp,3g2,mj2", audio_codec="aac")


def make_cfg(dry=False):
    page = PageConfig(key="page1", name="P1", times=["09:00"], ig_id="ig", token="tok",
                      folder_id="root1")
    return Config(pages={"page1": page}, dry_run=dry, telegram_user_id=USER,
                  retry_base_delay=0, posted_log="", drive_cleanup="move")


def cb(uid, data, user=USER):
    return {"update_id": uid, "callback_query": {"id": f"cb{uid}", "from": {"id": user}, "data": data}}


@pytest.fixture
def env():
    def build(updates, dry=False, ig=None, probe=lambda p: GOOD):
        state = State()
        state.add_awaiting("page1", "f1", "a.mp4", "t1", 5)
        tg, drive, ig = FakeTelegram(updates), FakeDrive(), ig or FakeIG()
        ctx = Context(cfg=make_cfg(dry), state=state, telegram=tg, drive=drive,
                      ig_factory=lambda p: ig, sleep=lambda s: None, probe=probe, transcode=None)
        return ctx, tg, drive, ig
    return build


def test_callback_roundtrip():
    kb = approval_keyboard("page1", "abc")
    assert parse_callback(kb[0][0]["callback_data"]) == ("post", "page1", "abc")
    assert parse_callback(kb[0][1]["callback_data"]) == ("skip", "page1", "abc")
    assert parse_callback(kb[1][0]["callback_data"]) == ("rewrite", "page1", "abc")
    assert parse_callback("garbage") is None


def test_rewrite_caption_updates_state_and_keeps_buttons(env, monkeypatch):
    ctx, tg, drive, ig = env([cb(1, "rewrite:page1:f1")])
    ctx.cfg.gemini_api_key = "fake-key"
    seen_angles = []

    def fake_gen(path, key, **kw):
        seen_angles.append(kw.get("angle"))
        return "New viral hook?\n\n#stickman #horrorstory"

    monkeypatch.setattr("src.caption.generate_caption", fake_gen)
    process_updates(ctx)
    assert seen_angles == ["debate"]
    assert ctx.state.get("f1")["caption"] == "New viral hook?\n\n#stickman #horrorstory"
    assert ctx.state.get("f1")["rewrite_count"] == 1
    assert tg.edits and isinstance(tg.edits[-1], tuple) and tg.edits[-1][1] is not None


def test_two_rewrite_taps_in_one_batch_both_count(env, monkeypatch):
    ctx, tg, drive, ig = env([cb(1, "rewrite:page1:f1"), cb(2, "rewrite:page1:f1")])
    ctx.cfg.gemini_api_key = "fake-key"
    monkeypatch.setattr("src.caption.generate_caption", lambda p, k, **kw: f"Hook {kw.get('angle')}\n\n#stickman")
    process_updates(ctx)
    assert ctx.state.get("f1")["rewrite_count"] == 2


def test_unauthorized_user_ignored(env):
    ctx, tg, drive, ig = env([cb(1, "post:page1:f1", user=999)])
    process_updates(ctx)
    assert ig.published == [] and ctx.state.get("f1")["status"] == AWAITING
    assert ctx.state.offset == 2


def test_post_publishes_once_despite_duplicate_taps(env):
    ctx, tg, drive, ig = env([cb(1, "post:page1:f1"), cb(2, "post:page1:f1")])
    process_updates(ctx)
    assert ig.published == ["c1"]
    assert ctx.state.get("f1")["status"] == POSTED
    assert drive.parents["f1"] == ["root1/posted"] and drive.parents["t1"] == ["root1/posted"]
    assert any(t.startswith("Posted ✅") and "instagram.com/reel/mc1" in t for t, _ in tg.sent)
    # a later run with a fresh batch (new seen-set) must still not re-post
    ctx.seen.clear()
    tg.updates.append(cb(3, "post:page1:f1"))
    process_updates(ctx)
    assert ig.published == ["c1"]
    assert "Already posted" in tg.answers


def test_skip_moves_file(env):
    ctx, tg, drive, ig = env([cb(1, "skip:page1:f1"), cb(2, "post:page1:f1")])
    process_updates(ctx)
    assert ctx.state.get("f1")["status"] == SKIPPED
    assert drive.parents["f1"] == ["root1/skipped"]
    assert ig.published == []


def test_dry_run_does_not_publish(env):
    ctx, tg, drive, ig = env([cb(1, "post:page1:f1")], dry=True)
    process_updates(ctx)
    assert ig.published == [] and ig.containers == {}
    assert ctx.state.get("f1")["status"] == DRY_RUN_OK
    assert drive.parents["f1"] == ["root1"]


def test_retries_then_succeeds(env):
    ctx, tg, drive, ig = env([cb(1, "post:page1:f1")], ig=FakeIG(fail_upload=2))
    process_updates(ctx)
    assert ctx.state.get("f1")["status"] == POSTED and len(ig.published) == 1


def test_fails_after_3_attempts_and_reports(env):
    ctx, tg, drive, ig = env([cb(1, "post:page1:f1")], ig=FakeIG(fail_upload=3))
    process_updates(ctx)
    assert ctx.state.get("f1")["status"] == FAILED
    assert any("failed" in t and "3 attempts" in t for t, _ in tg.sent)
    # user taps Post again -> retried and published
    ctx.seen.clear()
    tg.updates.append(cb(2, "post:page1:f1"))
    process_updates(ctx)
    assert ctx.state.get("f1")["status"] == POSTED


def test_quota_exceeded_keeps_item_awaiting(env):
    ctx, tg, drive, ig = env([cb(1, "post:page1:f1")], ig=FakeIG(quota=(100, 100)))
    process_updates(ctx)
    assert ctx.state.get("f1")["status"] == AWAITING and ig.published == []


def test_invalid_video_not_uploaded(env):
    bad = VideoInfo(size=1000, duration=10, width=1920, height=1080, codec="vp9", format_name="webm")
    ctx, tg, drive, ig = env([cb(1, "post:page1:f1")], probe=lambda p: bad)
    process_updates(ctx)
    assert ctx.state.get("f1")["status"] == INVALID and ig.containers == {}


def test_resume_after_crash_does_not_double_post(env):
    ig = FakeIG()
    ig.containers["c9"] = "PUBLISHED"
    ctx, tg, drive, ig = env([cb(1, "post:page1:f1")], ig=ig)
    ctx.state.mark("f1", "publishing", container_id="c9")
    process_updates(ctx)
    assert ig.published == [] and ctx.state.get("f1")["status"] == POSTED


def test_queue_picks_oldest_unknown_file_once():
    state, tg, drive = State(), FakeTelegram(), FakeDrive()
    cfg = make_cfg()
    now = datetime(2026, 12, 19, 9, 10, tzinfo=ZoneInfo("Asia/Kolkata"))
    run_queue(cfg, state, tg, drive, now)
    assert state.get("f1")["status"] == AWAITING and len(tg.sent) == 1
    assert tg.sent[0][1][0][0]["callback_data"] == "post:page1:f1"
    run_queue(cfg, state, tg, drive, now)  # same slot again -> nothing new
    assert len(tg.sent) == 1
    run_queue(cfg, state, tg, drive, now, force=True)  # forced -> next file
    assert state.get("f2")["status"] == AWAITING


def test_has_pending_exits_when_all_handled():
    from src.poll_job import has_pending
    s = State()
    assert not has_pending(s)
    s.add_awaiting("page1", "f1", "a.mp4", None, 1)
    assert has_pending(s)
    s.mark("f1", POSTED)
    assert not has_pending(s)
    s.add_awaiting("page1", "f2", "b.mp4", None, 2)
    s.mark("f2", SKIPPED)
    assert not has_pending(s)
