"""Tests for zero-intervention autonomous posting, Growth Meter, and Multi-Agent Studio helpers."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from src.config import Config, PageConfig
from src.growth import collect_page_growth, format_growth_telegram, milestone_meter
from src.poll_job import has_active, tick_timers
from src.queue_job import queue_one
from src.state import POSTED, State
from src.video import VideoInfo
from tools.puppet_reel.team_studio import compute_buffer_plan

IST = ZoneInfo("Asia/Kolkata")


class _FakeTG:
    def __init__(self):
        self.sent = []
        self.edited = []

    def send_message(self, chat_id, text, buttons=None):
        self.sent.append({"text": text, "buttons": buttons})
        return len(self.sent)

    def edit_message_text(self, chat_id, msg_id, text, buttons=None):
        self.edited.append({"msg_id": msg_id, "text": text, "buttons": buttons})


class _FakeDrive:
    def __init__(self, videos, captions=None):
        self._videos = list(videos)
        self._captions = captions or {}
        self.deleted = []

    def list_videos(self, folder_id):
        return list(self._videos)

    def find_caption(self, folder_id, name):
        return None, self._captions.get(name, f"Caption for {name}")

    def download(self, file_id, dest):
        with open(dest, "wb") as f:
            f.write(b"fake-mp4")

    def ensure_subfolder(self, parent, name):
        return f"sub_{name}"

    def get_parents(self, file_id):
        return ["root"]

    def delete(self, file_id):
        self.deleted.append(file_id)
        self._videos = [v for v in self._videos if v["id"] != file_id]
        return True


class _FakeIG:
    def __init__(self, followers=6, media_count=0, reels=None):
        self.followers = followers
        self.media_count = media_count
        self.reels = reels or []
        self.published = []

    def publishing_limit(self):
        return 0, 50

    def create_resumable_container(self, caption):
        return "cid_1", "https://upload.example/cid_1"

    def upload(self, cid, path, uri=None):
        return None

    def wait_until_finished(self, cid, interval=1, timeout=10, sleep=lambda x: None):
        return None

    def publish(self, cid):
        self.published.append(cid)
        return "mid_99"

    def permalink(self, media_id):
        return f"https://www.instagram.com/reel/{media_id}/"

    def container_status(self, cid):
        return "FINISHED"

    def profile_stats(self):
        return {
            "id": "ig2",
            "username": "jersey_unfolded",
            "followers_count": self.followers,
            "follows_count": 10,
            "media_count": self.media_count,
        }

    def own_reel_insights(self, limit=10):
        return list(self.reels)

    def post_comment(self, media_id, message):
        self.comments = getattr(self, "comments", [])
        self.comments.append((media_id, message))
        return "cmt_1"

    def create_resumable_story_container(self):
        return "story_cid_1", "https://upload.example/story_1"


def _valid_info():
    return VideoInfo(
        size=8_000_000, duration=45.0, width=1080, height=1920,
        codec="h264", format_name="mov,mp4,m4a,3gp,3g2,mj2", audio_codec="aac",
    )


def test_split_sidecar_and_first_comment_in_posted_telegram(tmp_path, monkeypatch):
    import src.poll_job as pj
    cap, fc = pj.split_caption_and_first_comment(
        "Line 1 hook.\n\n#Cricket\n\nFIRST_COMMENT: Papa ke liye ek line likho 👇"
    )
    assert "FIRST_COMMENT" not in cap
    assert cap == "Line 1 hook.\n\n#Cricket"
    assert fc == "Papa ke liye ek line likho 👇"

    cap2, fc2 = pj.split_caption_and_first_comment("Plain caption only\n#TeamIndia")
    assert cap2 == "Plain caption only\n#TeamIndia"
    assert fc2 == ""

    # End-to-end: sidecar first comment included in posted Telegram message (manual-paste label when API fails)
    orig_ctx = pj.Context
    monkeypatch.setattr(pj, "Context", lambda **kw: orig_ctx(probe=lambda p: _valid_info(), **kw))
    monkeypatch.setattr(pj.time, "sleep", lambda s: None)

    seen_captions = []

    class _NoCommentIG(_FakeIG):
        def create_resumable_container(self, caption):
            seen_captions.append(caption)
            return "cid_fc", "https://upload.example/cid_fc"

        def post_comment(self, media_id, message):
            raise RuntimeError("missing instagram_manage_comments")

    p2 = PageConfig(
        "page2", "Jersey Unfolded", ["13:00", "21:00"],
        ig_id="ig2", token="tok2", folder_id="f2",
        enabled=True, daily_post_quota=2, auto_publish=True,
        auto_first_comment=True, first_comment_template="Fallback Q?",
    )
    cfg = Config(
        pages={"page2": p2},
        telegram_user_id=1,
        state_file=str(tmp_path / "state.json"),
        growth_file=str(tmp_path / "growth.json"),
        posted_log=str(tmp_path / "posted.txt"),
        preconvert_ready=0,
        video={"max_size_mb": 300, "min_duration_s": 3, "max_duration_s": 900,
               "allowed_codecs": ["h264", "hevc"], "allowed_formats": ["mp4", "mov"],
               "aspect_ratio": 0.5625, "aspect_tolerance": 0.03, "max_width": 1920,
               "max_caption_chars": 2200, "max_hashtags": 30},
    )
    drive = _FakeDrive(
        [{"id": "v13", "name": "13_Richa.mp4", "size": "8000000"}],
        captions={"13_Richa.mp4": "Richa hook\n\n#RichaGhosh\n\nFIRST_COMMENT: Papa ke liye ek line likho 👇"},
    )
    ig = _NoCommentIG(followers=19, media_count=10)
    tg = _FakeTG()
    state = State()
    ok = queue_one(cfg, state, tg, drive, p2, now=datetime(2026, 12, 29, 21, 0, tzinfo=IST), ig_factory=lambda p: ig)
    assert ok is True
    assert seen_captions == ["Richa hook\n\n#RichaGhosh"]
    msg = tg.sent[0]["text"]
    assert "First comment (paste manually):" in msg
    assert "Papa ke liye ek line likho 👇" in msg


def test_autonomous_page_publishes_without_approval_and_sends_growth_meter(tmp_path, monkeypatch):
    import src.poll_job as pj
    orig_ctx = pj.Context
    monkeypatch.setattr(pj, "Context", lambda **kw: orig_ctx(probe=lambda p: _valid_info(), **kw))
    monkeypatch.setattr(pj.time, "sleep", lambda s: None)

    p2 = PageConfig(
        "page2", "Jersey Unfolded", ["13:00", "21:00"],
        ig_id="ig2", token="tok2", folder_id="f2",
        enabled=True, daily_post_quota=2, auto_publish=True,
    )
    cfg = Config(
        pages={"page2": p2},
        telegram_user_id=1,
        state_file=str(tmp_path / "state.json"),
        growth_file=str(tmp_path / "growth.json"),
        posted_log=str(tmp_path / "posted.txt"),
        preconvert_ready=0,
        video={"max_size_mb": 300, "min_duration_s": 3, "max_duration_s": 900,
               "allowed_codecs": ["h264", "hevc"], "allowed_formats": ["mp4", "mov"],
               "aspect_ratio": 0.5625, "aspect_tolerance": 0.03, "max_width": 1920,
               "max_caption_chars": 2200, "max_hashtags": 30},
    )
    # Intentionally unsorted order: 02 before 01 to verify deterministic filename sorting!
    drive = _FakeDrive([
        {"id": "v2", "name": "02_Harbhajan.mp4", "size": "8000000"},
        {"id": "v1", "name": "01_Rinku.mp4", "size": "8000000"},
    ])
    ig = _FakeIG(
        followers=14, media_count=1,
        reels=[{"id": "mid_99", "caption": "Shock hook line!\n#cricket", "views": 1200, "reach": 800,
                "replay_x": 1.5, "like_count": 120, "comments_count": 15, "saved": 40, "shares": 65,
                "permalink": "https://www.instagram.com/reel/mid_99/"}],
    )
    tg = _FakeTG()
    state = State()
    now = datetime(2026, 12, 24, 21, 0, tzinfo=IST)

    ok = queue_one(cfg, state, tg, drive, p2, now=now, ig_factory=lambda p: ig)
    assert ok is True
    # Deterministic alphabetical pick: 01_Rinku first!
    assert state.get("v1")["status"] == POSTED
    assert state.get("v1")["autonomous"] is True
    assert state.get("v2") is None
    assert ig.published == ["cid_1"]

    # Exactly ONE Telegram message sent, ZERO buttons (no approval card!)
    assert len(tg.sent) == 1
    assert tg.sent[0]["buttons"] is None
    msg = tg.sent[0]["text"]
    assert "Posted on Jersey Unfolded" in msg
    assert "01_Rinku.mp4" in msg
    assert "Growth Meter (@jersey_unfolded)" in msg
    assert "1,200" in msg and "1.50x" in msg
    assert "Drive queue: <b>1</b>" in msg

    # Zero idle polling / zero 4-min panic alerts!
    assert has_active(state) is False
    ctx = pj.Context(cfg=cfg, state=state, telegram=tg, drive=drive, ig_factory=lambda p: ig,
                     now_fn=lambda: datetime.now(timezone.utc) + timedelta(minutes=20))
    assert tick_timers(ctx) == []
    assert len(tg.sent) == 1

    # Verify growth.json persisted cleanly
    saved = json.loads((tmp_path / "growth.json").read_text(encoding="utf-8"))
    assert saved["pages"]["page2"]["followers_count"] == 14
    assert saved["pages"]["page2"]["best_reel"]["hook"] == "Shock hook line!"


def test_non_autonomous_page_still_sends_approval_card():
    p1 = PageConfig("page1", "StickMan Dimension", ["12:00"], folder_id="f1", enabled=True, auto_publish=False)
    cfg = Config(pages={"page1": p1}, telegram_user_id=1)
    drive = _FakeDrive([{"id": "a1", "name": "horror.mp4", "size": "1000000"}])
    tg = _FakeTG()
    state = State()

    ok = queue_one(cfg, state, tg, drive, p1, now=datetime(2026, 12, 24, 12, 0, tzinfo=IST))
    assert ok is True
    assert state.get("a1")["status"] == "awaiting_approval"
    assert len(tg.sent) == 1
    assert tg.sent[0]["buttons"] is not None  # approval keyboard preserved!


def test_growth_milestone_and_zero_post_edge_case():
    assert milestone_meter(6)["target"] == 100
    assert milestone_meter(150)["target"] == 500
    assert milestone_meter(1200)["target_label"] == "5K"

    p2 = PageConfig("page2", "Jersey Unfolded", ["13:00"], ig_id="ig2", folder_id="f2")
    st = State()
    ig = _FakeIG(followers=6, media_count=0, reels=[])
    dr = _FakeDrive([{"id": "v1", "name": "01.mp4"}, {"id": "v2", "name": "02.mp4"}])
    snap = collect_page_growth(p2, ig, dr, st, "2026-12-24", quota=2)
    assert snap["followers_count"] == 6
    assert snap["followers_delta"] == 0
    assert snap["avg_replay_x"] == 0.0
    assert snap["queue_remaining"] == 2
    assert snap["runway_days"] == 1.0
    txt = format_growth_telegram("Jersey Unfolded", "01.mp4", "", snap)
    assert "6" in txt and "2</b> reel(s) left" in txt


def test_team_studio_buffer_and_dedup():
    mem = {
        "target_queue_buffer": 4,
        "max_reels_per_batch": 2,
        "next_episode_number": 3,
        "produced": [{"hero": "Rinku Singh"}, {"hero": "Harbhajan Singh"}],
        "backlog": [
            {"priority": 1, "hero": "Rinku Singh"},       # duplicate -> must exclude
            {"priority": 2, "hero": "MS Dhoni"},
            {"priority": 3, "hero": "Yashasvi Jaiswal"},
            {"priority": 4, "hero": "Mohammed Siraj"},
        ],
    }
    plan = compute_buffer_plan(mem, queue_count=1)
    assert plan["deficit"] == 3
    assert plan["needed_now"] == 2  # capped at max_reels_per_batch
    assert [r["hero"] for r in plan["recommended"]] == ["MS Dhoni", "Yashasvi Jaiswal"]

    full = compute_buffer_plan(mem, queue_count=4)
    assert full["needed_now"] == 0
    assert full["recommended"] == []


def test_cloud_art_framing_and_decode(tmp_path):
    import base64
    import io
    from PIL import Image
    from tools.puppet_reel.cloud_art import build_panel_prompt, cover, _decode_cf_image

    img = Image.new("RGB", (1024, 1024), (240, 200, 100))
    framed = cover(img, 1080, 1920)
    assert framed.size == (1080, 1920)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")

    class _FakeResp:
        headers = {"content-type": "application/json"}
        content = b""

        def json(self):
            return {"success": True, "result": {"image": b64}}

    decoded = _decode_cf_image(_FakeResp())
    assert decoded.size == (1024, 1024)

    pr = build_panel_prompt("young Indian cricket puppet", {"idx": 0, "scene": "holds a bat", "mood": "STADIUM"})
    assert "middle 50% width" in pr and "gold brass split-pin" in pr and "No text" in pr


def test_empty_drive_triggers_cloud_self_healing_when_cf_configured(tmp_path, monkeypatch):
    import src.poll_job as pj
    import tools.puppet_reel.cloud_produce as cp

    fake_mp4 = tmp_path / "Jersey_Unfolded_03_MS_Dhoni.mp4"
    fake_mp4.write_bytes(b"fake-video-bytes")

    monkeypatch.setenv("ALLOW_CLOUD_FALLBACK", "1")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "acc_123")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "tok_456")
    orig_ctx = pj.Context
    monkeypatch.setattr(pj, "Context", lambda **kw: orig_ctx(probe=lambda p: _valid_info(), **kw))
    monkeypatch.setattr(pj.time, "sleep", lambda s: None)
    monkeypatch.setattr(
        cp, "produce_one_cloud_reel",
        lambda wd, page_key="page2": {
            "episode": 3,
            "hero": "MS Dhoni",
            "filename": "Jersey_Unfolded_03_MS_Dhoni.mp4",
            "mp4_path": str(fake_mp4),
            "caption_text": "Ticket collector se World Cup winner! #indiancricket",
        },
    )

    p2 = PageConfig(
        "page2", "Jersey Unfolded", ["13:00", "21:00"],
        ig_id="ig2", token="tok2", folder_id="f2",
        enabled=True, daily_post_quota=2, auto_publish=True,
    )
    cfg = Config(
        pages={"page2": p2},
        telegram_user_id=1,
        gemini_api_key="gem_test",
        state_file=str(tmp_path / "state.json"),
        growth_file=str(tmp_path / "growth.json"),
        posted_log=str(tmp_path / "posted.txt"),
        preconvert_ready=0,
        video={"max_size_mb": 300, "min_duration_s": 3, "max_duration_s": 900,
               "allowed_codecs": ["h264", "hevc"], "allowed_formats": ["mp4", "mov"],
               "aspect_ratio": 0.5625, "aspect_tolerance": 0.03, "max_width": 1920,
               "max_caption_chars": 2200, "max_hashtags": 30},
    )
    drive = _FakeDrive([])  # EMPTY Drive folder!
    ig = _FakeIG(followers=10, media_count=1)
    tg = _FakeTG()
    state = State()

    ok = queue_one(cfg, state, tg, drive, p2, now=datetime(2026, 12, 25, 13, 0, tzinfo=IST), ig_factory=lambda p: ig)
    assert ok is True
    assert ig.published == ["cid_1"]
    assert drive.deleted == []  # never touched Drive delete!
    assert len(tg.sent) == 1
    assert "Jersey_Unfolded_03_MS_Dhoni.mp4" in tg.sent[0]["text"]
    assert "Growth Meter" in tg.sent[0]["text"]


def test_empty_drive_without_cf_secrets_alerts_safely(tmp_path, monkeypatch):
    monkeypatch.delenv("ALLOW_CLOUD_FALLBACK", raising=False)
    monkeypatch.delenv("CLOUDFLARE_ACCOUNT_ID", raising=False)
    monkeypatch.delenv("CLOUDFLARE_API_TOKEN", raising=False)
    p2 = PageConfig("page2", "Jersey Unfolded", ["13:00"], ig_id="ig2", folder_id="f2", auto_publish=True)
    cfg = Config(pages={"page2": p2}, telegram_user_id=1, gemini_api_key="gem_test")
    drive = _FakeDrive([])
    tg = _FakeTG()
    state = State()

    ok = queue_one(cfg, state, tg, drive, p2, now=datetime(2026, 12, 25, 13, 0, tzinfo=IST))
    assert ok is False
    assert len(tg.sent) == 1
    assert "no reels left in Drive" in tg.sent[0]["text"]


def test_empty_drive_blocks_cloud_flux_autopost_by_default(tmp_path, monkeypatch):
    monkeypatch.delenv("ALLOW_CLOUD_FALLBACK", raising=False)
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "acc_123")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "tok_456")
    p2 = PageConfig("page2", "Jersey Unfolded", ["13:00"], ig_id="ig2", folder_id="f2", auto_publish=True)
    cfg = Config(pages={"page2": p2}, telegram_user_id=1, gemini_api_key="gem_test")
    drive = _FakeDrive([])
    tg = _FakeTG()
    state = State()

    ok = queue_one(cfg, state, tg, drive, p2, now=datetime(2026, 12, 26, 21, 0, tzinfo=IST))
    assert ok is False
    assert len(tg.sent) == 1
    assert "no reels left in Drive" in tg.sent[0]["text"]


def test_script_delayed_reveal_leak_detector():
    from tools.puppet_reel.team_studio import _check_name_leak

    early = "MS Dhoni station pe ticket check karta tha aur phir usne World Cup jeeta " + ("mehnat " * 20)
    leaked1, pct1 = _check_name_leak(early, "MS Dhoni")
    assert leaked1 is True and pct1 < 0.2

    delayed = ("Ek ladka station pe ticket check karta tha " * 10) + "Naam MS Dhoni aur itihaas badal gaya!"
    leaked2, pct2 = _check_name_leak(delayed, "MS Dhoni")
    assert leaked2 is False and pct2 >= 0.75


def test_auto_first_comment_and_story_teaser_boosters(tmp_path, monkeypatch):
    import src.poll_job as pj

    orig_ctx = pj.Context
    monkeypatch.setattr(pj, "Context", lambda **kw: orig_ctx(probe=lambda p: _valid_info(), **kw))
    monkeypatch.setattr(pj.time, "sleep", lambda s: None)
    monkeypatch.setattr(
        pj.video, "make_story_teaser",
        lambda src, dst, max_seconds=12.0: open(dst, "wb").write(b"fake-story-12s"),
    )

    p2 = PageConfig(
        "page2", "Jersey Unfolded", ["13:00", "21:00"],
        ig_id="ig2", token="tok2", folder_id="f2",
        enabled=True, daily_post_quota=2, auto_publish=True,
        auto_story=True, auto_first_comment=True,
        first_comment_template="75% se pehle naam guess kiya? 👇",
    )
    cfg = Config(
        pages={"page2": p2},
        telegram_user_id=1,
        state_file=str(tmp_path / "state.json"),
        growth_file=str(tmp_path / "growth.json"),
        posted_log=str(tmp_path / "posted.txt"),
        preconvert_ready=0,
        video={"max_size_mb": 300, "min_duration_s": 3, "max_duration_s": 900,
               "allowed_codecs": ["h264", "hevc"], "allowed_formats": ["mp4", "mov"],
               "aspect_ratio": 0.5625, "aspect_tolerance": 0.03, "max_width": 1920,
               "max_caption_chars": 2200, "max_hashtags": 30},
    )
    drive = _FakeDrive([{"id": "v3", "name": "03_Dhoni.mp4", "size": "8000000"}])
    ig = _FakeIG(followers=15, media_count=2)
    tg = _FakeTG()
    state = State()

    ok = queue_one(cfg, state, tg, drive, p2, now=datetime(2026, 12, 25, 13, 0, tzinfo=IST), ig_factory=lambda p: ig)
    assert ok is True
    # Both Reel ("cid_1") AND 12s Story Teaser ("story_cid_1") published!
    assert ig.published == ["cid_1", "story_cid_1"]
    assert ig.comments == [("mid_99", "75% se pehle naam guess kiya? 👇")]
    assert "First comment posted" in tg.sent[0]["text"]
    assert "12s Story teaser live" in tg.sent[0]["text"]


def test_self_improving_growth_brain(tmp_path):
    from src.growth import diagnose_growth, format_growth_telegram

    brain = diagnose_growth(avg_watch_time_s=11.9, like_rate_pct=3.9, share_rate_pct=0.0, total_shares=0, total_views=2344)
    assert brain["status"] == "optimizing"
    assert brain["art_validated"] is True
    assert brain["target_words_min"] == 128 and brain["target_words_max"] == 152
    assert brain["target_duration_s"] == "45-48s"
    assert brain["anti_cliche_mystery"] is True and brain["bgm_enabled"] is True

    snap = {
        "username": "jersey_unfolded",
        "followers_count": 5,
        "followers_delta": 0,
        "posts_today": 1,
        "daily_quota": 2,
        "media_count": 2,
        "recent_reels_count": 2,
        "views": 2344,
        "reach": 2027,
        "avg_replay_x": 1.16,
        "avg_watch_time_s": 11.9,
        "saves": 3,
        "shares": 0,
        "queue_remaining": 4,
        "runway_days": 2.0,
        "growth_brain": brain,
    }
    msg = format_growth_telegram("Jersey Unfolded", "04_Virat.mp4", "", snap)
    assert "11.9s" in msg and "Auto-Tune:" in msg


def test_portrait_fetch_and_non_spoiler_plan(tmp_path, monkeypatch):
    from tools.puppet_reel import plan_and_voice as pv
    from tools.puppet_reel.team_studio import _check_name_leak

    # 1) Mocked Wikipedia portrait fetch
    fake_bytes = b"\xff\xd8\xff" + b"x" * 9000

    class _MockResp:
        def __init__(self, status, data=None, content=b""):
            self.status_code = status
            self._data = data or {}
            self.content = content

        def json(self):
            return self._data

    def _mock_get(url, headers=None, timeout=15):
        if "summary" in url:
            return _MockResp(200, {"thumbnail": {"source": "https://upload.wikimedia.org/vk.jpg"}})
        return _MockResp(200, content=fake_bytes)

    monkeypatch.setattr(pv.requests, "get", _mock_get)
    dest = tmp_path / "ref_portrait.jpg"
    got = pv.fetch_cricketer_portrait("Virat Kohli", dest)
    assert got == dest and dest.exists() and dest.stat().st_size > 8000

    # 2) build_plan 1-to-1 panel mapping & top_strip non-spoiler scrub before reveal
    fake_plan = {
        "title": "3 AM Call",
        "cricketer_name": "Virat Kohli",
        "hero_desc": "chiseled jaw, sharp beard, brass rivets",
        "panels": [{"idx": i, "scene": f"s{i}", "mood": "NIGHT"} for i in range(16)],
        "scenes": [
            {"devanagari": "क", "roman": "Raat ke teen baje phone baja.", "acting_tag": "[tense]",
             "top_strip": "VIRAT KOHLI — RAAZ", "bubble": "", "panel_idx": 5, "zoom": 1.0, "dramatic_pause": False},
            {"devanagari": "ख", "roman": "Naam — Virat Kohli!", "acting_tag": "[reveal]",
             "top_strip": "VIRAT KOHLI — KING", "bubble": "BOOM", "panel_idx": 14, "zoom": 1.0, "dramatic_pause": True},
        ],
    }
    monkeypatch.setattr(pv, "gemini_json", lambda *a, **kw: fake_plan)
    out = pv.build_plan({}, "Raat ke teen baje phone baja. Naam — Virat Kohli!")
    assert [s["panel_idx"] for s in out["scenes"]] == [0, 1]
    assert "KOHLI" not in out["scenes"][0]["top_strip"] and "VIRAT" not in out["scenes"][0]["top_strip"]
    assert "VIRAT KOHLI" in out["scenes"][1]["top_strip"]

    # 3) Growth-brain word bounds check with mystery leak detector
    tight_script = ("Raat ke teen baje ek phone baja aur zindagi ruk gayi " * 6) + "Naam — Virat Kohli!"
    assert 60 <= len(tight_script.split()) <= 86
    leaked, pct = _check_name_leak(tight_script, "Virat Kohli")
    assert leaked is False and pct >= 0.78


def test_auto_publish_strictly_preserves_episode_order(tmp_path, monkeypatch):
    import src.poll_job as pj

    orig_ctx = pj.Context
    monkeypatch.setattr(pj, "Context", lambda **kw: orig_ctx(probe=lambda p: _valid_info(), **kw))
    monkeypatch.setattr(pj.time, "sleep", lambda s: None)

    p2 = PageConfig(
        "page2", "Jersey Unfolded", ["13:00", "21:00"],
        ig_id="ig2", token="tok2", folder_id="f2",
        enabled=True, daily_post_quota=2, auto_publish=True,
    )
    cfg = Config(
        pages={"page2": p2},
        telegram_user_id=1,
        state_file=str(tmp_path / "state.json"),
        growth_file=str(tmp_path / "growth.json"),
        posted_log=str(tmp_path / "posted.txt"),
        preconvert_ready=0,
        video={"max_size_mb": 300, "min_duration_s": 3, "max_duration_s": 900,
               "allowed_codecs": ["h264", "hevc"], "allowed_formats": ["mp4", "mov"],
               "aspect_ratio": 0.5625, "aspect_tolerance": 0.03, "max_width": 1920,
               "max_caption_chars": 2200, "max_hashtags": 30},
    )
    # Episode 20 is BOTH newer AND in ready_h264 — auto_publish must STILL pick 04_Virat first!
    drive = _FakeDrive([
        {"id": "v20", "name": "Jersey_Unfolded_20_Yashasvi_Jaiswal.mp4", "size": "8000000", "createdTime": "2026-12-25T10:00:00Z"},
        {"id": "v04", "name": "Jersey_Unfolded_04_Virat_Kohli.mp4", "size": "8000000", "createdTime": "2026-12-24T10:00:00Z"},
    ])
    state = State(data={"ready_h264": ["v20"]})
    ig = _FakeIG(followers=10, media_count=1)
    tg = _FakeTG()

    ok = queue_one(cfg, state, tg, drive, p2, now=datetime(2026, 12, 25, 21, 0, tzinfo=IST), ig_factory=lambda p: ig)
    assert ok is True
    assert state.get("v04")["status"] == POSTED
    assert state.get("v20") is None


def test_shreyesbagall_aligned_backlog_config_and_bgm(tmp_path):
    from pathlib import Path
    from src.config import load_config
    from tools.puppet_reel.team_studio import _load_json, compute_buffer_plan

    repo = Path(__file__).resolve().parents[1]
    cfg = load_config(str(repo / "config.yaml"))
    p2 = cfg.pages["page2"]
    assert 4 <= len(p2.seed_hashtags) <= 5
    assert "follow kar lo" in p2.cta_style.lower()
    assert "comment" in p2.first_comment_template.lower()

    mem = _load_json(repo / "tools" / "puppet_reel" / "channel_memory.json", {})
    plan = compute_buffer_plan(mem, queue_count=0)
    top_heroes = [r["hero"] for r in plan["recommended"]]
    produced_names = {str(p.get("hero", "")).strip().lower() for p in (mem.get("produced") or [])}
    assert len(top_heroes) == 2 and all(h.lower() not in produced_names for h in top_heroes)

    # Ensure TTS payload NEVER leaks inline [acting_tag] stage directions into spoken audio!
    from tools.puppet_reel.plan_and_voice import build_tts_payload
    payload = build_tts_payload([
        {"devanagari": "टीम में सबसे नीचे।", "acting_tag": "[hushed, heavy heartbreak]"},
        {"devanagari": "[loud] नाम — रोहित शर्मा!", "acting_tag": "[reveal]"},
    ])
    assert "[" not in payload and "]" not in payload
    assert "hushed" not in payload.lower() and "heartbreak" not in payload.lower()
    assert "टीम में सबसे नीचे।" in payload and "नाम — रोहित शर्मा!" in payload


def test_jersey_reel_skill_installed_and_loaded(monkeypatch):
    from tools.puppet_reel import team_studio as ts

    skill_txt = ts.load_jersey_reel_skill()
    assert "name: jersey-reel" in skill_txt
    for required_section in (
        "### 1. SCRIPT (Roman Hinglish)",
        "### 2. VOICEOVER",
        "### 3. TOP STRIPS",
        "### 4. IMAGE PROMPTS",
        "### 5. CAPTION",
        "### 6. FIRST COMMENT",
        "130–150 words",
        "middle 20%–72% vertical band",
        "ZERO like/share/follow/bhejo",
    ):
        assert required_section in skill_txt

    class _FakeWiki:
        status_code = 200

        def json(self):
            return {"extract": "Dhruv Jurel is an Indian international cricketer whose father served in the Kargil War."}

    monkeypatch.delenv("SERPER_API_KEY", raising=False)
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    monkeypatch.setattr(ts.requests, "get", lambda *a, **kw: _FakeWiki())
    facts = ts._verify_hero_facts_web("Dhruv Jurel", "Kargil soldier father")
    assert "Kargil War" in facts

    # Verify noisy hashtag sanitizer enforces <=5 clean laser tags
    from tools.puppet_reel.team_studio import sanitize_shreyes_hashtags
    from src.growth import diagnose_growth
    noisy = "Papa chahte the fauji.\n\n#viralreels #explorepage #motivation #DhruvJurel #Salute #TeamIndia #CricketStory #OriginStory"
    cleaned = sanitize_shreyes_hashtags(noisy, "Dhruv Jurel", max_tags=5)
    tags = [w for w in cleaned.split() if w.startswith("#")]
    assert len(tags) == 5
    assert "#DhruvJurel" in tags
    assert not any(t.lower() in {"#viralreels", "#explorepage", "#motivation"} for t in tags)

    # Verify Growth Brain targets @shreyesbagall 45-50s 3-Act mini-movie length (130-156w, 5 laser tags)
    scaling = diagnose_growth(avg_watch_time_s=24.0, like_rate_pct=4.5, share_rate_pct=1.8, total_shares=12, total_views=5000)
    assert scaling["status"] == "scaling" and scaling["target_words_max"] >= 150 and scaling["max_hashtags"] == 5
    optimizing = diagnose_growth(avg_watch_time_s=11.5, like_rate_pct=9.0, share_rate_pct=0.3, total_shares=10, total_views=5000)
    assert optimizing["target_duration_s"] == "45-48s" and optimizing["target_words_min"] == 128


def test_xerox_46s_visual_metaphors_and_audio_arc(tmp_path):
    import numpy as np
    import wave
    from PIL import Image
    from tools.puppet_reel import xerox_engine as xe

    # 1) All 4 literal visual metaphor builders + speech bubble + night->sunrise render cleanly at 1080x1920
    left = Image.new("RGB", (xe.W, xe.H), (120, 48, 128))
    right = Image.new("RGB", (xe.W, xe.H), (62, 168, 96))
    sp = xe.draw_split_crossroads(left, right, 0.5, left_label="DANCE?", right_label="CRICKET?")
    assert sp.size == (xe.W, xe.H)

    diya = xe.draw_memorial_diya_rain(Image.new("RGB", (xe.W, xe.H)), 0.8)
    assert diya.size == (xe.W, xe.H)

    shelf = xe.draw_empty_trophy_shelf(Image.new("RGB", (xe.W, xe.H)), 1.2)
    assert shelf.size == (xe.W, xe.H)

    heads = {"hero_smile": xe.make_procedural_head("bro_smile")}
    arch = xe.draw_marquee_reveal_arch(Image.new("RGB", (xe.W, xe.H)), heads, "MITHALI RAJ", 0.5)
    assert arch.size == (xe.W, xe.H)

    sky = xe.blend_night_to_sunrise(0.65)
    assert sky.size == (xe.W, xe.H)

    # 2) Clean punctuation stripping on bottom caption strip words
    assert xe._clean_cap_word("ghungroo—") == "GHUNGROO"
    assert xe._clean_cap_word('"taal"...') == "TAAL"

    # 3) Seamless BGM arc with sad_windows ducking + twist_s swell bridges pauses (< 1.5% dead air!)
    vo = tmp_path / "vo.wav"
    sr = 44100
    dur = 6.0
    pcm = np.zeros(int(dur * sr), dtype=np.int16)
    # 2 short speech bursts separated by a 2.0s pause (33%+ raw silence!)
    t_b = np.arange(int(1.2 * sr), dtype=np.float32) / sr
    burst = (np.sin(2 * np.pi * 180.0 * t_b) * 14000).astype(np.int16)
    pcm[int(0.2 * sr):int(0.2 * sr) + len(burst)] = burst
    pcm[int(3.4 * sr):int(3.4 * sr) + len(burst)] = burst
    with wave.open(str(vo), "wb") as wf:
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(sr); wf.writeframes(pcm.tobytes())

    mixed = tmp_path / "mixed.wav"
    xe.mix_xerox_audio(
        vo, dur, mixed,
        wipe_times=[2.2, 4.4],
        pivot_s=2.8,
        reveal_s=4.5,
        twist_s=3.6,
        sad_windows=[(1.4, 2.8)],
    )
    raw_da = xe.measure_audio_dead_air(vo)
    da = xe.measure_audio_dead_air(mixed)
    assert raw_da["dead_air_pct"] > 50.0
    # 0.25s fade-in + 1.3s fade-out contribute ~0.35s on a 6s clip (~0.76% on a 46s Reel!)
    assert da["dead_air_s"] <= 0.5, f"Expected seamless BGM bridging across 2s pause, got raw={raw_da}, mixed={da}"


def test_hook_gate_and_clean_rinku_renderer():
    from tools.puppet_reel import slice_render_send as srs
    from tools.puppet_reel.team_studio import _check_hook_quality

    # 1) Second 0-2 Cricket + Concrete Sacrifice Hook Gate
    ok_bad, reason_bad = _check_hook_quality(
        "Raat teen baje phone baja. Doosri taraf se aawaz aayi, sab khatam ho gaya! Subah bada match tha."
    )
    assert ok_bad is False and "raat teen baje phone" in reason_bad.lower()

    ok_vague, _ = _check_hook_quality("Andhere kamre mein woh akela baitha soch raha tha ki zindagi kahan le jayegi.")
    assert ok_vague is False

    ok_yuvraj, _ = _check_hook_quality("Ek over. Paanch gend. Paanch chhakke. Aur gend uske haath mein thi.")
    assert ok_yuvraj is True

    ok_jurel, _ = _check_hook_quality("Papa Kargil mein lade the. Bat ke liye maa ne sone ki chain bech di.")
    assert ok_jurel is True

    # 2) Verify restored Rinku-era renderer has NO articulation warp, NO split-screen, NO scorecards
    for removed_fn in (
        "_articulate_marionette_foreground",
        "compose_paper_split_screen",
        "extract_scorecard_events",
        "detect_sub_beats",
        "synthesize_emotional_bgm",
    ):
        assert not hasattr(srs, removed_fn)
