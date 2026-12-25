"""Tests for generic multi-channel config, caption isolation, per-page quotas,
slot routing, posted-log isolation, and scripts/add_channel.py helpers."""
from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from scripts.add_channel import extract_drive_folder_id, merge_channel_secret
from src.caption import build_prompt
from src.config import Config, PageConfig, load_config
from src.queue_job import run_queue, trend_context
from src.state import State, append_posted_log, load_posted_log

IST = ZoneInfo("Asia/Kolkata")


def test_channels_secrets_json_loading_and_env_precedence(tmp_path):
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(
        """
daily_post_quota: 5
pages:
  page1:
    name: "Horror Page"
    times: ["12:00"]
  page2:
    enabled: true
    name: "Cricket Page"
    daily_post_quota: 2
    times: ["13:00", "21:00"]
    language: "Hinglish"
    voice: "Charon"
    use_trends: false
    niche: "Hindi cricket origin stories"
    seed_hashtags: ["#TeamIndia", "cricketstories"]
  page3:
    enabled: false
    name: "Disabled Page"
    times: ["15:00"]
trends:
  page: page1
  use_in_captions: true
""",
        encoding="utf-8",
    )
    cs = json.dumps({
        "page1": {"ig_id": "cs1", "token": "cstok1", "folder_id": "csf1"},
        "page2": {"ig_id": "ig2", "token": "tok2", "folder_id": "fold2"},
    })
    cfg = load_config(str(cfg_file), env={
        "CHANNELS_SECRETS_JSON": cs,
        "IG_PAGE1_ID": "env_ig1",   # individual env var overrides CHANNELS_SECRETS_JSON
    })
    assert list(cfg.active_pages.keys()) == ["page1", "page2"]
    assert cfg.pages["page1"].ig_id == "env_ig1"
    assert cfg.pages["page1"].token == "cstok1"
    assert cfg.pages["page1"].use_trends is True
    assert cfg.quota_for("page1") == 5

    p2 = cfg.pages["page2"]
    assert p2.ig_id == "ig2" and p2.token == "tok2" and p2.folder_id == "fold2"
    assert p2.use_trends is False
    assert p2.seed_hashtags == ["teamindia", "cricketstories"]
    assert cfg.quota_for(p2) == 2
    assert cfg.quota_for("page3") == 5  # falls back to global default


def test_caption_and_trend_isolation_for_non_trend_page(tmp_path, monkeypatch):
    import src.trends as tr
    monkeypatch.setattr(tr, "load_trends", lambda: {
        "suggested_hashtags": ["pisachini", "stickmanhorror"],
        "top_hooks": ["Your reflection blinked late"],
        "ai_playbook": {"seo_keywords": ["hindi horror animation"]},
    })
    p1 = PageConfig("page1", "StickMan Dimension", ["12:00"], use_trends=True)
    p2 = PageConfig(
        "page2", "Jersey Unfolded", ["13:00"],
        niche="Hindi paper-cutout cricket origin stories",
        language="Hinglish",
        cta_style="Send this to a true cricket fan",
        seed_hashtags=["indiancricket", "teamindia"],
        use_trends=False,
    )
    cfg = Config(pages={"page1": p1, "page2": p2}, trends={"use_in_captions": True}, growth_file=str(tmp_path / "growth.json"))
    assert trend_context(cfg, p1)["trending_hashtags"] == ["pisachini", "stickmanhorror"]
    assert trend_context(cfg, p2) == {}

    prompt = build_prompt(
        page_name=p2.name,
        niche=p2.niche,
        language=p2.language,
        cta_style=p2.cta_style,
        seed_hashtags=p2.seed_hashtags,
        trending_hashtags=trend_context(cfg, p2).get("trending_hashtags"),
    )
    assert "Hindi paper-cutout cricket origin stories" in prompt
    assert "Hinglish" in prompt
    assert "Send this to a true cricket fan" in prompt
    assert "#indiancricket" in prompt and "#teamindia" in prompt
    assert "pisachini" not in prompt and "stickmanhorror" not in prompt


def test_posted_log_is_isolated_per_page(tmp_path):
    log_path = str(tmp_path / "posted.txt")
    append_posted_log(log_path, "page1", "id_p1", "reel1.mp4", "posted", "https://ig/p1")
    append_posted_log(log_path, "page2", "id_p2", "reel2.mp4", "skipped")

    all_ids, all_names = load_posted_log(log_path)
    assert all_ids == {"id_p1", "id_p2"}
    assert all_names == {"reel1.mp4", "reel2.mp4"}

    ids1, names1 = load_posted_log(log_path, page="page1")
    ids2, names2 = load_posted_log(log_path, page="page2")
    assert ids1 == {"id_p1"} and names1 == {"reel1.mp4"}
    assert ids2 == {"id_p2"} and names2 == {"reel2.mp4"}


class _FakeTG:
    def __init__(self):
        self.msgs = []

    def send_message(self, chat_id, text, buttons=None):
        self.msgs.append(text)
        return len(self.msgs)


class _FakeDrive:
    def __init__(self, files_by_folder):
        self.files_by_folder = files_by_folder

    def list_videos(self, folder_id):
        return self.files_by_folder.get(folder_id, [])

    def find_caption(self, folder_id, name):
        return None, f"Caption for {name}"


def test_smart_slot_routing_page_filter_and_disabled_skip():
    p1 = PageConfig("page1", "StickMan Dimension", ["12:00", "19:00"], folder_id="f1", enabled=True, daily_post_quota=5)
    p2 = PageConfig("page2", "Jersey Unfolded", ["13:00", "21:00"], folder_id="f2", enabled=True, daily_post_quota=2)
    p3 = PageConfig("page3", "Draft Page", ["12:00"], folder_id="f3", enabled=False)
    cfg = Config(pages={"page1": p1, "page2": p2, "page3": p3}, telegram_user_id=1)
    drive = _FakeDrive({
        "f1": [{"id": "v1", "name": "a.mp4", "size": "1000"}],
        "f2": [{"id": "v2", "name": "a.mp4", "size": "1000"}],
        "f3": [{"id": "v3", "name": "c.mp4", "size": "1000"}],
    })

    # 1. At 12:02 IST with no page_filter -> smart routing triggers ONLY page1 (skips page2 & disabled page3)
    st = State()
    tg = _FakeTG()
    run_queue(cfg, st, tg, drive, datetime(2026, 12, 24, 12, 2, tzinfo=IST), now_mode=True)
    assert set(st.items.keys()) == {"v1"}

    # 2. At 13:01 IST with no page_filter -> smart routing triggers ONLY page2
    st2 = State()
    tg2 = _FakeTG()
    run_queue(cfg, st2, tg2, drive, datetime(2026, 12, 24, 13, 1, tzinfo=IST), now_mode=True)
    assert set(st2.items.keys()) == {"v2"}

    # 3. Explicit page_filter='page2' even outside slot window -> runs ONLY page2
    st3 = State()
    tg3 = _FakeTG()
    run_queue(cfg, st3, tg3, drive, datetime(2026, 12, 24, 15, 30, tzinfo=IST), now_mode=True, page_filter="page2")
    assert set(st3.items.keys()) == {"v2"}

    # 4. Manual trigger outside all windows with no page_filter -> runs both active pages (never disabled page3)
    st4 = State()
    tg4 = _FakeTG()
    run_queue(cfg, st4, tg4, drive, datetime(2026, 12, 24, 15, 30, tzinfo=IST), now_mode=True)
    assert set(st4.items.keys()) == {"v1", "v2"}

    # 5. Per-page daily_post_quota: page2 stops at 2 posts even though global/page1 quota is 5
    st5 = State()
    st5.inc_posts("page2", "2026-12-24")
    st5.inc_posts("page2", "2026-12-24")
    tg5 = _FakeTG()
    run_queue(cfg, st5, tg5, drive, datetime(2026, 12, 24, 13, 0, tzinfo=IST), now_mode=True, page_filter="page2")
    assert st5.items == {}
    assert any("2/2" in m for m in tg5.msgs)


def test_add_channel_helpers():
    url = "https://drive.google.com/drive/folders/1AbCdEfGhIjKlMnOpQrStUvWx?usp=sharing"
    assert extract_drive_folder_id(url) == "1AbCdEfGhIjKlMnOpQrStUvWx"
    assert extract_drive_folder_id("1AbCdEfGhIjKlMnOpQrStUvWx") == "1AbCdEfGhIjKlMnOpQrStUvWx"

    merged = merge_channel_secret("", "page2", "ig2", "tok2", "fold2")
    merged2 = merge_channel_secret(merged, "page3", "ig3", "tok3", "fold3")
    parsed = json.loads(merged2)
    assert parsed["page2"] == {"ig_id": "ig2", "token": "tok2", "folder_id": "fold2"}
    assert parsed["page3"] == {"ig_id": "ig3", "token": "tok3", "folder_id": "fold3"}
