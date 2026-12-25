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


def test_animated_puppet_chroma_key_pose_registration_and_word_sync(tmp_path):
    import wave
    import numpy as np
    from PIL import Image, ImageDraw
    from tools.puppet_reel.animate_puppet_reel import (
        _select_pose_and_pop,
        compute_audio_envelope,
        extract_two_poses,
        key_chroma_green_to_rgba,
    )

    # Build synthetic 16:9 #00FF00 2-pose sprite sheet where Pose B raises a bat high overhead!
    sheet = Image.new("RGB", (640, 360), (0, 255, 0))
    d = ImageDraw.Draw(sheet)
    # Pose A (Left): cream paper border + blue jersey body (y=110..320)
    d.rectangle([120, 110, 220, 320], fill=(246, 240, 224))
    d.rectangle([130, 120, 210, 310], fill=(35, 95, 190))
    # Pose B (Right): same body (y=110..320) + tall raised bat overhead (y=40..120)!
    d.rectangle([420, 110, 520, 320], fill=(246, 240, 224))
    d.rectangle([430, 120, 510, 310], fill=(35, 95, 190))
    d.rectangle([395, 40, 425, 130], fill=(210, 165, 110))

    sheet_path = tmp_path / "kohli_sheet.jpg"
    sheet.save(sheet_path, quality=95)

    # 1. Single crop chroma-key removes #00FF00 cleanly while keeping cream-white border opaque
    single_rgba = key_chroma_green_to_rgba(sheet.crop((0, 0, 320, 360)))
    arr_s = np.asarray(single_rgba)
    assert arr_s[0, 0, 3] == 0  # outer corner transparent
    assert arr_s[arr_s.shape[0] // 2, arr_s.shape[1] // 2, 3] > 245  # body center opaque

    # 2. extract_two_poses registers Pose A & Pose B onto IDENTICAL canvas dimensions so body never shrinks!
    pa_path, pb_path = extract_two_poses(sheet_path, tmp_path, "sp_test")
    pa = Image.open(pa_path)
    pb = Image.open(pb_path)
    assert pa.size == pb.size
    assert pa.mode == "RGBA" and pb.mode == "RGBA"

    # 3. Word-synced pose switching alternates Pose 0 <-> Pose 1 and triggers squash-and-stretch pop
    words = [[0.02, 0.35, "Raat"], [0.35, 0.78, "teen"], [0.78, 1.25, "baje"], [1.25, 1.85, "Papa"], [1.85, 2.5, "gaye"]]
    p0, sx0, sy0 = _select_pose_and_pop(0.10, 2.7, words, 0)
    p1, sx1, sy1 = _select_pose_and_pop(0.37, 2.7, words, 0)  # right after word[1] switch at 0.35s!
    assert p0 == 0 and (sx0, sy0) == (1.0, 1.0)
    assert p1 == 1 and sx1 > 1.03 and sy1 < 0.97  # squash-and-stretch pop active!

    # 4. Audio RMS envelope rises on loud speech samples and drops to 0 on silence
    wav_p = tmp_path / "voice.wav"
    sr = 24000
    t = np.arange(sr) / float(sr)
    pcm = np.zeros(sr, dtype=np.int16)
    pcm[sr // 4 : (3 * sr) // 4] = (np.sin(2 * np.pi * 220 * t[: sr // 2]) * 18000).astype(np.int16)
    with wave.open(str(wav_p), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    env = compute_audio_envelope(wav_p, fps=30)
    assert env[2] < 0.05  # silent start
    assert max(env[10:20]) > 0.75  # loud speech middle


def test_storybook_bgm_synthesizer_and_frame_payload(tmp_path):
    import wave
    import numpy as np
    from tools.puppet_reel.render_storybook_reel import build_frame_payload, synthesize_emotional_bgm

    bgm_p = tmp_path / "bgm.wav"
    synthesize_emotional_bgm(4.0, bgm_p, sr=22050)
    with wave.open(str(bgm_p), "rb") as wf:
        assert wf.getnchannels() == 2
        pcm = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16)
    assert len(pcm) > 44100 and np.max(np.abs(pcm)) > 5000

    scenes = [
        {"dur": 2.0, "words": [[0.0, 0.9, "Raat"], [0.9, 1.8, "teen"]]},
        {"dur": 2.0, "words": [[0.0, 1.0, "Subah"], [1.0, 1.9, "batting"]]},
    ]
    env = [0.4] * 130
    pl0 = build_frame_payload(scenes, env, [0, 60], [60, 60], 0, 10)
    assert pl0["inTransition"] is False and pl0["chunkWords"] == ["RAAT", "TEEN"]
    pl1 = build_frame_payload(scenes, env, [0, 60], [60, 60], 1, 3)
    assert pl1["inTransition"] is True and pl1["prev"]["sceneIdx"] == 0


def test_realistic_skinned_rig_keying_and_two_bone_warp():
    import numpy as np
    from PIL import Image, ImageDraw
    from tools.puppet_reel.realistic_skinned_rig import key_realistic_rgba, warp_two_bone_limb

    im = Image.new("RGB", (320, 480), (0, 255, 0))
    d = ImageDraw.Draw(im)
    d.rectangle([110, 80, 210, 400], fill=(28, 92, 200))
    rgba = key_realistic_rgba(im)
    assert rgba.shape[2] == 4
    assert rgba[0, 0, 3] == 0
    assert rgba[rgba.shape[0] // 2, rgba.shape[1] // 2, 3] > 240

    limb_rgba = np.zeros((260, 260, 4), dtype=np.uint8)
    limb_rgba[40:200, 115:145] = [220, 170, 130, 255]
    info = {
        "rgba": limb_rgba,
        "p1": np.array([130.0, 50.0], dtype=np.float32),
        "p2": np.array([130.0, 125.0], dtype=np.float32),
        "p3": np.array([130.0, 195.0], dtype=np.float32),
    }
    warped, (rx0, ry0), wr_pos = warp_two_bone_limb(info, -45.0, -35.0, pad=180)
    assert warped.shape[2] == 4 and int(warped[..., 3].max()) > 200
    assert rx0 >= 0 and ry0 >= 0 and len(wr_pos) == 2
