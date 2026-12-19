from datetime import datetime, timedelta, timezone

from src.config import Config, PageConfig
from src.trends import (analyse, extract_hashtags, format_report, hook, pick_hashtags,
                        run_trends, score)

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)


def ts(hours_ago):
    return (NOW - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%S+0000")


def test_extract_hashtags_and_hook():
    cap = "Day 2. 12:08 AM #Stickman #horror\nmore #animation"
    assert extract_hashtags(cap) == ["stickman", "horror", "animation"]
    assert hook(cap) == "Day 2. 12:08 AM"


def test_score_prefers_fresh_and_engaged():
    fresh = {"like_count": 1000, "comments_count": 50, "timestamp": ts(2)}
    old = {"like_count": 1000, "comments_count": 50, "timestamp": ts(72)}
    assert score(fresh, NOW) > score(old, NOW)
    # follower normalisation: same engagement on a smaller account scores higher
    assert score(fresh, NOW, followers=10_000) > score(fresh, NOW, followers=1_000_000)


def test_pick_hashtags_respects_weekly_budget():
    log = {f"t{i}": (NOW - timedelta(days=1)).isoformat() for i in range(29)}
    picked = pick_hashtags(["t0", "new1", "new2"], ["new3"], log, NOW, per_run=6, budget=30)
    assert picked == ["t0", "new1"]          # t0 free (already used), only 1 new slot left
    old_log = {"x": (NOW - timedelta(days=9)).isoformat()}
    assert pick_hashtags(["x"], [], old_log, NOW, 6, 30) == ["x"]


def test_analyse_discovers_cooccurring_hashtags():
    items = [{"id": str(i), "score": i, "caption": "wow #stickman #newtrend #creepy", "timestamp": ts(3)}
             for i in range(5)]
    r = analyse(items, "Asia/Kolkata", exclude={"stickman"}, top_n=3)
    assert [x["id"] for x in r["top"]] == ["4", "3", "2"]
    assert "newtrend" in r["discovered_hashtags"] and "stickman" not in r["discovered_hashtags"]
    assert "stickman" in r["trending_hashtags"]


class FakeIG:
    def hashtag_id(self, name):
        return f"h_{name}"

    def hashtag_media(self, hid, edge="top_media", limit=50):
        return [
            {"id": f"{hid}_{edge}_1", "media_type": "VIDEO", "like_count": 500, "comments_count": 20,
             "caption": "Unknown number texts you #stickman #scary", "permalink": "https://ig/p/1", "timestamp": ts(5)},
            {"id": f"{hid}_{edge}_img", "media_type": "IMAGE", "like_count": 9999, "timestamp": ts(1)},
        ]

    def business_discovery(self, username, limit=25):
        raise RuntimeError("code=10 not allowed")


class FakeTG:
    def __init__(self):
        self.sent = []

    def send_message(self, chat_id, text, buttons=None):
        self.sent.append(text)
        return 1


def test_run_trends_end_to_end():
    cfg = Config(pages={"page1": PageConfig("page1", "P", [])}, telegram_user_id=1,
                 trends={"seed_hashtags": ["stickman", "animation"], "competitors": ["rival"],
                         "per_run": 2, "top_n": 5})
    tg = FakeTG()
    data = run_trends(cfg, FakeIG(), tg, NOW, {})
    assert data["queried"] == ["stickman", "animation"]
    assert all(t["media_type"] == "VIDEO" for t in data["top"])      # images filtered out
    assert set(data["hashtag_log"]) == {"stickman", "animation"}
    assert "scary" in data["suggested_hashtags"]
    assert "Trend Radar" in tg.sent[0] and "Public Content Access" in tg.sent[0]


def test_format_report_handles_empty():
    r = {"top": [], "trending_hashtags": [], "best_hours": [], "avg_caption_len": 0}
    assert "No reels found" in format_report(r, [], [], NOW)
