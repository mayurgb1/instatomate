from datetime import datetime, timedelta, timezone

from src.config import Config, PageConfig
from src.trends import (analyse, extract_hashtags, extract_mentions, format_report, hook,
                        pick_hashtags, run_trends, score)

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)


def ts(hours_ago):
    return (NOW - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%S+0000")


def test_extract_hashtags_and_hook():
    cap = "Day 2. 12:08 AM #Stickman #horror #f4f #follow\nmore #animation"
    assert extract_hashtags(cap) == ["stickman", "horror", "animation"]
    assert hook(cap) == "Day 2. 12:08 AM"
    assert extract_mentions("by @Stick.Dimension. and mail a@b.com @x_y") == ["stick.dimension", "x_y"]


def test_breakout_and_debate_metrics():
    from src.trends import apply_breakout_multipliers
    items = [
        {"id": "1", "source": "@a", "score": 10.0, "like_count": 1000, "comments_count": 10},
        {"id": "2", "source": "@a", "score": 10.0, "like_count": 1000, "comments_count": 10},
        {"id": "3", "source": "@a", "score": 50.0, "like_count": 1000, "comments_count": 80},
    ]
    out = apply_breakout_multipliers(items)
    assert out[2]["breakout_x"] == 5.0
    assert out[2]["debate_pct"] == 8.0
    assert out[2]["rank_score"] > out[2]["score"]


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
    items = [{"id": str(i), "score": i, "caption": "wow #stickman #newtrend #creepy #acct" + str(i),
              "source": f"@acct{i}", "timestamp": ts(3)} for i in range(5)]
    r = analyse(items, "Asia/Kolkata", exclude={"stickman"}, top_n=3)
    assert [x["id"] for x in r["top"]] == ["4", "3", "2"]
    assert "newtrend" in r["discovered_hashtags"] and "stickman" not in r["discovered_hashtags"]
    assert "stickman" in r["trending_hashtags"]
    assert not any(t.startswith("acct") for t in r["trending_hashtags"])   # brand tags filtered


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
        if username == "rival":
            return {"followers_count": 50_000, "media": {"data": [
                {"id": "r1", "media_product_type": "REELS", "like_count": 900, "comments_count": 40,
                 "caption": "collab with @newguy and @rival #stickman", "permalink": "https://ig/r1", "timestamp": ts(4)}]}}
        raise RuntimeError("code=110 Invalid user id")


class FakeTG:
    def __init__(self):
        self.sent = []

    def send_message(self, chat_id, text, buttons=None):
        self.sent.append(text)
        return 1


def test_run_trends_end_to_end():
    cfg = Config(pages={"page1": PageConfig("page1", "P", [])}, telegram_user_id=1,
                 trends={"seed_hashtags": ["stickman", "animation"], "competitors": ["rival", "ghost"],
                         "per_run": 2, "top_n": 5})
    tg = FakeTG()
    data = run_trends(cfg, FakeIG(), tg, NOW, {})
    assert data["queried"] == ["stickman", "animation"]
    assert all(t.get("media_type") == "VIDEO" or t.get("media_product_type") == "REELS" for t in data["top"])
    assert set(data["hashtag_log"]) == {"stickman", "animation"}
    assert "scary" in data["suggested_hashtags"]
    assert "newguy" in data["discovered_competitors"]          # snowball discovery
    assert "ghost" in data["bad_competitors"]                  # personal/invalid accounts skipped forever
    assert data["competitor_stats"]["rival"]["followers"] == 50_000
    assert "Trend Radar" in tg.sent[0] and "@newguy" in tg.sent[0]


def test_hashtag_app_review_block_pauses_hashtags():
    class BlockedIG(FakeIG):
        def hashtag_id(self, name):
            raise RuntimeError("code=10: To use 'Instagram Public Content Access', ... must be reviewed")
    cfg = Config(pages={"page1": PageConfig("page1", "P", [])}, telegram_user_id=1,
                 trends={"seed_hashtags": ["a", "b"], "competitors": ["rival"]})
    tg = FakeTG()
    data = run_trends(cfg, BlockedIG(), tg, NOW, {})
    assert data["hashtag_blocked_until"] and data["top"]       # competitor radar still produced results
    calls = []
    class CountIG(BlockedIG):
        def hashtag_id(self, name):
            calls.append(name)
            return super().hashtag_id(name)
    run_trends(cfg, CountIG(), FakeTG(), NOW + timedelta(days=1), data)
    assert calls == []                                       # paused, no wasted API calls


def test_format_report_handles_empty():
    r = {"top": [], "trending_hashtags": [], "best_hours": [], "avg_caption_len": 0}
    assert "No new unseen reels" in format_report(r, [], [], NOW)


def test_no_duplicate_reels_across_consecutive_runs():
    items = [
        {"id": f"r{i}", "source": f"@acc{i % 3}", "score": 100 - i, "like_count": 1000,
         "comments_count": 50, "caption": f"Hook {i} #animation", "timestamp": ts(4)}
        for i in range(10)
    ]
    r1 = analyse(items, "Asia/Kolkata", set(), top_n=4, seen_ids=set(), max_per_account=2, now=NOW)
    ids1 = {x["id"] for x in r1["top"]}
    assert len(ids1) == 4
    # Run 2 with ids1 marked seen -> 100% different reels!
    r2 = analyse(items, "Asia/Kolkata", set(), top_n=4, seen_ids=ids1, max_per_account=2, now=NOW)
    ids2 = {x["id"] for x in r2["top"]}
    assert len(ids2) == 4 and ids1.isdisjoint(ids2)


def test_links_file_only_reel_urls_and_deduped(tmp_path):
    from src.trends import append_links_file
    p = str(tmp_path / "links.txt")
    reels = [
        {"permalink": "https://www.instagram.com/reel/AAA/"},
        {"permalink": "https://www.instagram.com/reel/BBB/"},
        {"permalink": ""},
        {"permalink": "https://example.com/not-instagram"},
    ]
    assert append_links_file(p, reels) == 2
    # Same reels again (one with tracking params) -> nothing new added
    assert append_links_file(p, [{"permalink": "https://www.instagram.com/reel/AAA/?igsh=x"}]) == 0
    lines = open(p, encoding="utf-8").read().splitlines()
    assert lines == ["https://www.instagram.com/reel/AAA/", "https://www.instagram.com/reel/BBB/"]



def test_links_appended_to_drive_favourites(tmp_path, monkeypatch):
    import src.drive as drive_mod
    remote = {"text": "https://www.instagram.com/reel/MINE/\n"}
    searched = []

    class FakeDrive(drive_mod.DriveClient):
        def __init__(self, sa_info):
            pass

        def find_file(self, name, folder_id=None):
            searched.append(name)
            return "fav123"

        def read_text(self, file_id):
            return remote["text"]

        def write_text(self, file_id, text):
            remote["text"] = text

    monkeypatch.setattr(drive_mod, "DriveClient", FakeDrive)
    monkeypatch.delenv("LINKS_FILE_ID", raising=False)

    class ReelIG(FakeIG):
        def business_discovery(self, username, limit=25):
            if username == "rival":
                return {"followers_count": 50_000, "media": {"data": [
                    {"id": "r1", "media_product_type": "REELS", "like_count": 900, "comments_count": 40,
                     "caption": "hook #stickman", "permalink": "https://www.instagram.com/reel/NEW/",
                     "timestamp": ts(4)}]}}
            raise RuntimeError("code=110 Invalid user id")

    cfg = Config(pages={"page1": PageConfig("page1", "P", [])}, telegram_user_id=1,
                 google_sa_info={"type": "service_account"},
                 trends={"seed_hashtags": [], "competitors": ["rival"], "top_n": 5,
                         "links_file": str(tmp_path / "links.txt"),
                         "drive_links_file": "favourite reels.txt"})
    # Yesterday's leftovers in state are dropped; file is overwritten with today's links only
    data = {"favourites": {"day": "2000-01-01", "scores": {"https://www.instagram.com/reel/OLD/": 99}}}
    run_trends(cfg, ReelIG(), FakeTG(), NOW, data)
    assert searched == ["favourite reels.txt"]
    assert remote["text"].splitlines() == ["https://www.instagram.com/reel/NEW/"]


def test_merge_today_favourites_ranked_and_merged():
    from src.trends import merge_today_favourites
    now = datetime(2026, 12, 21, 17, 0)
    data = {}
    merge_today_favourites(data, [{"permalink": "https://www.instagram.com/reel/A/", "rank_score": 5}], now)
    out = merge_today_favourites(data, [
        {"permalink": "https://www.instagram.com/reel/B/?igsh=x", "rank_score": 9},
        {"permalink": "https://www.instagram.com/reel/A/", "rank_score": 3},
    ], now)
    assert out == ["https://www.instagram.com/reel/B/", "https://www.instagram.com/reel/A/"]
    # Next day starts fresh
    out2 = merge_today_favourites(data, [{"permalink": "https://www.instagram.com/reel/C/", "rank_score": 1}],
                                  datetime(2026, 12, 22, 8, 0))
    assert out2 == ["https://www.instagram.com/reel/C/"]


def test_drive_append_lines_dedupes():
    from src.drive import DriveClient
    sent = {}

    class Req:
        def __init__(self, v): self.v = v
        def execute(self): return self.v

    class Files:
        def get_media(self, fileId, supportsAllDrives): return Req(b"https://www.instagram.com/reel/A/")
        def update(self, fileId, media_body, supportsAllDrives):
            sent["body"] = media_body.getbytes(0, media_body.size()).decode()
            return Req({})

    class Svc:
        def files(self): return Files()

    d = DriveClient(service=Svc())
    n = d.append_lines("x", ["https://www.instagram.com/reel/A/?igsh=1", "https://www.instagram.com/reel/B/"])
    assert n == 1
    assert sent["body"] == "https://www.instagram.com/reel/A/\nhttps://www.instagram.com/reel/B/\n"


def test_trends_main_skips_when_ran_today_and_favourites_has_links(monkeypatch):
    import src.trends as tr
    from zoneinfo import ZoneInfo
    today = datetime.now(timezone.utc).astimezone(ZoneInfo("Asia/Kolkata")).date().isoformat()
    cfg = Config(pages={"page1": PageConfig("page1", "P", [])}, telegram_user_id=1,
                 telegram_token="x", google_sa_info={"type": "service_account"},
                 trends={"drive_links_file": "Favourite Reels.txt"})
    monkeypatch.setattr(tr, "load_config", lambda: cfg)
    monkeypatch.setattr(tr, "load_trends", lambda: {"favourites": {"day": today, "scores": {}}})
    monkeypatch.setattr(tr, "favourites_link_count", lambda c: 7)
    ran = []
    monkeypatch.setattr(tr, "run_trends", lambda *a, **k: ran.append(1) or {})
    monkeypatch.delenv("TRENDS_FORCE", raising=False)
    assert tr.main() == 0 and ran == []


def test_trends_main_runs_on_new_day_even_if_favourites_has_links(monkeypatch):
    import src.trends as tr
    cfg = Config(pages={"page1": PageConfig("page1", "P", [], ig_id="1", token="t")}, telegram_user_id=1,
                 telegram_token="x", google_sa_info={"type": "service_account"},
                 trends={"drive_links_file": "Favourite Reels.txt"})
    monkeypatch.setattr(tr, "load_config", lambda: cfg)
    monkeypatch.setattr(tr, "load_trends", lambda: {"favourites": {"day": "2000-01-01", "scores": {}}})
    monkeypatch.setattr(tr, "favourites_link_count", lambda c: 20)
    monkeypatch.setattr(tr, "save_trends", lambda d: None)
    ran = []
    monkeypatch.setattr(tr, "run_trends", lambda *a, **k: ran.append(1) or {})
    monkeypatch.delenv("TRENDS_FORCE", raising=False)
    assert tr.main() == 0 and ran == [1]
