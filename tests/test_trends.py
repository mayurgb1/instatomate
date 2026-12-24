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



def test_hard_freshness_cutoff_never_falls_back_to_year_old_reels():
    items = [
        {"id": "fresh1", "source": "@a", "score": 50.0, "like_count": 8000, "comments_count": 90,
         "caption": "Part 1 horror #stickman", "timestamp": ts(10)},
        {"id": "ancient1", "source": "@a", "score": 999.0, "like_count": 500_000, "comments_count": 4000,
         "caption": "1 year ago hit #stickman", "timestamp": ts(24 * 365)},
        {"id": "stale30d", "source": "@b", "score": 500.0, "like_count": 100_000, "comments_count": 900,
         "caption": "25 days old #stickman", "timestamp": ts(24 * 25)},
    ]
    r = analyse(items, "Asia/Kolkata", set(), top_n=10, now=NOW, max_age_days=14)
    assert [x["id"] for x in r["top"]] == ["fresh1"]


def test_true_breakout_blocks_fake_700x_boost_on_recent_flop():
    from src.trends import apply_breakout_multipliers
    # Simulate an account with 5 old 50K-like posts (low age-decayed score) and 1 brand-new 1,200-like flop
    old_posts = [
        {"id": f"old{i}", "source": "@big", "like_count": 50_000, "comments_count": 400,
         "timestamp": ts(24 * 300), "score": score({"like_count": 50_000, "comments_count": 400, "timestamp": ts(24 * 300)}, NOW, 180_000)}
        for i in range(5)
    ]
    flop = {
        "id": "flop_new", "source": "@big", "like_count": 1200, "comments_count": 12,
        "timestamp": ts(10), "score": score({"like_count": 1200, "comments_count": 12, "timestamp": ts(10)}, NOW, 180_000),
    }
    real_hit = {
        "id": "hit_new", "source": "@big", "like_count": 90_000, "comments_count": 800,
        "timestamp": ts(10), "score": score({"like_count": 90_000, "comments_count": 800, "timestamp": ts(10)}, NOW, 180_000),
    }
    apply_breakout_multipliers(old_posts + [flop, real_hit], now=NOW)
    assert flop["breakout_x"] < 0.5            # exposed as a flop, NOT 700x!
    assert real_hit["breakout_x"] > 2.0        # genuine viral breakout


def test_quality_floor_rejects_trailers_and_big_account_flops():
    from src.trends import passes_quality_floor
    trailer = {"like_count": 40_000, "comments_count": 200, "followers": 300_000,
               "caption": "Watch the official trailer in theaters Friday!", "timestamp": ts(6)}
    big_flop = {"like_count": 1266, "comments_count": 19, "followers": 471_000,
                "caption": "Why germs are good", "timestamp": ts(12)}
    small_rocket = {"like_count": 1600, "comments_count": 45, "followers": 22_000,
                    "caption": "Rule 1: Never open door 3 at 3:15 AM", "timestamp": ts(8)}
    viral_banger = {"like_count": 65_000, "comments_count": 630, "followers": 11_000_000,
                    "caption": "What happens if you fall into liquid nitrogen?", "timestamp": ts(7)}
    assert not passes_quality_floor(trailer, NOW, min_likes=2500)
    assert not passes_quality_floor(big_flop, NOW, min_likes=2500)
    assert passes_quality_floor(small_rocket, NOW, min_likes=2500)
    assert passes_quality_floor(viral_banger, NOW, min_likes=2500)


def test_ai_curate_and_rerank_drops_boring_and_boosts_hooks(monkeypatch):
    import src.trends as tr
    cands = [
        {"id": "pony", "source": "@a", "like_count": 5000, "comments_count": 40, "score": 80.0,
         "rank_score": 80.0, "caption": "Making my friends into cute ponies!", "timestamp": ts(5)},
        {"id": "hook1", "source": "@b", "like_count": 18000, "comments_count": 310, "score": 75.0,
         "rank_score": 75.0, "caption": "Rule 1: If your reflection blinks late, run.", "timestamp": ts(6)},
    ]
    fake_json = """{
      "judgments": [
        {"idx": 0, "keep": false, "viral_score": 12},
        {"idx": 1, "keep": true, "viral_score": 96}
      ],
      "why_trending": "Second-person uncanny horror rule triggers instant curiosity.",
      "hook_templates": ["Rule 1: If [X] happens at [TIME], never [ACTION]."],
      "seo_keywords": ["night shift horror rules", "creepy animated story"],
      "best_hashtags": ["nightshiftrules", "stickmanhorror", "whatwouldyoudo", "f4f"]
    }"""
    monkeypatch.setattr(tr, "_gemini_text", lambda *a, **k: fake_json)
    top, pb = tr.ai_curate_and_rerank("key", cands, top_n=5, niche="horror animation", now=NOW)
    assert [x["id"] for x in top] == ["hook1"]
    assert top[0]["ai_viral_score"] == 96.0
    assert "nightshiftrules" in pb["best_hashtags"] and "f4f" not in pb["best_hashtags"]



def test_rate_limit_stops_early_and_preserves_existing_top():
    calls = []

    class RateLimitedIG(FakeIG):
        def hashtag_id(self, name):
            return None

        def business_discovery(self, username, limit=18):
            calls.append(username)
            raise RuntimeError("HTTP 403 code=4 subcode=None: (#4) Application request limit reached")

    cfg = Config(pages={"page1": PageConfig("page1", "P", [])}, telegram_user_id=1,
                 trends={"seed_hashtags": [], "competitors": [f"u{i}" for i in range(10)]})
    existing = {"top": [{"id": "keep1", "permalink": "https://www.instagram.com/reel/KEEP1/"}]}
    tg = FakeTG()
    out = run_trends(cfg, RateLimitedIG(), tg, NOW, existing)
    assert len(calls) <= 2                     # stopped on first batch instead of hammering all 10!
    assert out["top"][0]["id"] == "keep1"      # existing top reels preserved intact!



def test_own_insights_feedback_loop_and_multipart_not_penalized():
    from src.trends import summarise_own_winners, passes_quality_floor
    standalone = {"like_count": 5000, "comments_count": 60, "caption": "$10,000,000 or save the cleaner?", "timestamp": ts(4)}
    part4 = {"like_count": 5000, "comments_count": 60, "caption": "Part 4 | Boiler battery grid died", "timestamp": ts(4)}
    # Multi-part stories (Part 1-4) are NOT penalized or blocked so full series post in order
    assert score(standalone, NOW) == score(part4, NOW)
    assert passes_quality_floor(part4, NOW, min_likes=2500, min_comments=18)

    class InsightsIG:
        def own_reel_insights(self, limit=10):
            return [
                {"id": "flop1", "caption": "Part 3 | Boiler battery", "views": 40, "reach": 38, "replay_x": 1.05,
                 "like_count": 0, "comments_count": 0, "saved": 0, "shares": 0, "timestamp": ts(20)},
                {"id": "win1", "caption": "$10,000,000 or save the cleaner? Your choice has deadly consequences",
                 "views": 1781, "reach": 1034, "replay_x": 1.72, "like_count": 35, "comments_count": 0,
                 "saved": 2, "shares": 0, "permalink": "https://www.instagram.com/reel/DhQDQXYhw5-/", "timestamp": ts(2)},
            ]

    winners = summarise_own_winners(InsightsIG(), NOW)
    assert len(winners) == 1
    assert winners[0]["id"] == "win1"
    assert winners[0]["views"] == 1781 and winners[0]["replay_x"] == 1.72



def test_blocks_deleted_cheap_archetypes_iq_gaming_kling_and_mega_flop():
    from src.trends import passes_quality_floor
    iq_slop = {"like_count": 22_139, "comments_count": 25, "followers": 608_919,
               "caption": "Lowest To Highest IQ Egyptians Racing A Muscle Man #agbaps", "timestamp": ts(8)}
    gta_skit = {"like_count": 68_294, "comments_count": 440, "followers": 323_737,
                "caption": "Trying to be a good person in GTA6 #GTA6 #animation #funny #gaming", "timestamp": ts(10)}
    kling_ad = {"like_count": 7_999, "comments_count": 46, "followers": 219_215,
                "caption": "All systems go… Made using kling 4.5 preview #cyberpunk #anime", "timestamp": ts(9)}
    mega_flop = {"like_count": 5_982, "comments_count": 49, "followers": 1_273_829,
                 "caption": "The Steel Nemesis", "timestamp": ts(12)}
    kept_story = {"like_count": 50_241, "comments_count": 1_875, "followers": 148_006,
                  "caption": "Your family forgot you at home! What would you do? #animation #storytime", "timestamp": ts(10)}
    kept_3d = {"like_count": 140_958, "comments_count": 891, "followers": 11_617_053,
               "caption": "How FNAF Was Invented 🤔", "timestamp": ts(10)}
    assert not passes_quality_floor(iq_slop, NOW, min_likes=2500, min_comments=18)
    assert not passes_quality_floor(gta_skit, NOW, min_likes=2500, min_comments=18)
    assert not passes_quality_floor(kling_ad, NOW, min_likes=2500, min_comments=18)
    assert not passes_quality_floor(mega_flop, NOW, min_likes=2500, min_comments=18)
    assert passes_quality_floor(kept_story, NOW, min_likes=2500, min_comments=18)
    assert passes_quality_floor(kept_3d, NOW, min_likes=2500, min_comments=18)


def test_gemini_json_mode_cascades_when_first_model_emits_broken_json():
    import src.trends as tr

    class FakeResp:
        def __init__(self, status_code, text_part):
            self.status_code = status_code
            self.text = text_part
            self._part = text_part

        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": self._part}]}}]}

    class FakeSession:
        def __init__(self):
            self.calls = []

        def post(self, url, headers=None, json=None, timeout=None):
            self.calls.append(url)
            if "gemini-3-flash-preview" in url:
                return FakeResp(200, '{"judgments": [{"idx": 0, BROKEN JSON')
            return FakeResp(200, '{"judgments": [{"idx": 0, "keep": true, "viral_score": 95}]}')

    sess = FakeSession()
    out = tr._gemini_text("k", "prompt", model=["gemini-3-flash-preview", "gemini-3.5-flash-lite"],
                          session=sess, json_mode=True)
    assert '"viral_score": 95' in out
    assert len(sess.calls) == 2



def test_google_search_for_ig_serper_and_tavily():
    from src.trends import search_google_for_ig

    class FakeResp:
        def __init__(self, status_code, payload):
            self.status_code = status_code
            self._payload = payload
            self.text = str(payload)

        def json(self):
            return self._payload

    class FakeSerperSession:
        def post(self, url, headers=None, json=None, timeout=None):
            assert "google.serper.dev" in url and json.get("tbs") == "qdr:w"
            return FakeResp(200, {
                "organic": [
                    {"link": "https://www.instagram.com/pisachini_3d/reel/ABC123/", "title": "Pisachini Part 1", "snippet": ""},
                    {"link": "https://www.instagram.com/reel/XYZ789/", "title": "Dark Tales (@haunted_haveli_anim) • Instagram", "snippet": "collab @ghost_rules"},
                    {"link": "https://www.instagram.com/reel/AAA/", "title": "bhoot_kahani_3d on Instagram: Part 1", "snippet": ""},
                ]
            })

    found = search_google_for_ig(set(), serper_key="sk", max_queries=1, session=FakeSerperSession())
    assert found == ["pisachini_3d", "haunted_haveli_anim", "ghost_rules", "bhoot_kahani_3d"]

    class FakeTavilySession:
        def post(self, url, headers=None, json=None, timeout=None):
            assert "api.tavily.com" in url and json.get("days") == 7
            return FakeResp(200, {
                "results": [
                    {"url": "https://www.instagram.com/pishachini_stories/reel/QWE/", "title": "Pishachini", "content": ""},
                ]
            })

    found2 = search_google_for_ig({"pisachini_3d"}, tavily_key="tk", max_queries=1, session=FakeTavilySession())
    assert found2 == ["pishachini_stories"]



def test_refresh_dynamic_seeds_cleans_tags_and_queries(monkeypatch):
    import src.trends as tr
    fake_json = '{"hashtags": ["#Pisachini", "f4f", "Bhootiya_Kahani", "WhatWouldYouDo", "a"], "queries": ["site:instagram.com \\"pisachini\\" OR horror animation part 1", "short", "deadly choice stickman animation reels"]}'
    monkeypatch.setattr(tr, "_gemini_text", lambda *a, **k: fake_json)
    tags, queries = tr.refresh_dynamic_seeds("fake-key", "horror animation")
    assert tags == ["pisachini", "bhootiya_kahani", "whatwouldyoudo"]
    assert "f4f" not in tags and "a" not in tags
    assert len(queries) == 2
    assert "site:" not in queries[0] and "OR" not in queries[0]



def test_hidden_like_count_viral_reel_passes_quality_floor():
    from src.trends import effective_likes, passes_quality_floor
    # Mirrors @katha.lok.hindi viral Reels where creator hides like count (like_count=None, comments=328)
    hidden_hit = {
        "like_count": None, "comments_count": 328, "followers": 145_405,
        "caption": "अम्मा राख बन गई… पर उसी रात किसी ने फिर से रोटी बनाई 😨 #hindihorror #bhootkikahani",
        "timestamp": ts(16),
    }
    assert effective_likes(hidden_hit) == 328 * 75
    assert score(hidden_hit, NOW, 145_405) > 100
    assert passes_quality_floor(hidden_hit, NOW, min_likes=2500, min_comments=18)


def test_account_niche_gate_blocks_celebs_podcasts_tv_and_anime():
    from src.trends import is_niche_account
    # Celebrities, podcasts, TV serial channels, anime fanpages -> REJECTED
    ok, _ = is_niche_account("shehnaazgill", {"name": "Shehnaaz Gill", "biography": "Actor", "followers_count": 19_000_000},
                             [{"media_type": "VIDEO", "caption": "Your favourite distraction #shehnaazgill"}])
    assert not ok
    ok, _ = is_niche_account("beerbiceps", {"name": "Ranveer Allahbadia", "biography": "Podcaster", "followers_count": 4_180_000},
                             [{"media_type": "VIDEO", "caption": "I just love being in love #travel #beerbiceps"}])
    assert not ok
    ok, _ = is_niche_account("theranveershowpodcast", {"name": "TRS", "biography": "Podcast", "followers_count": 1_900_000},
                             [{"media_type": "VIDEO", "caption": "Yash As Ravan #Bollywood"}])
    assert not ok
    ok, _ = is_niche_account("jiohotstar.uk", {"name": "JioHotstar UK", "biography": "TV Shows", "followers_count": 350_000},
                             [{"media_type": "VIDEO", "caption": "Anupamaa #Anupamaa"}])
    assert not ok
    ok, _ = is_niche_account("aananaonin", {"name": "Aana", "biography": "Clips", "followers_count": 260_000},
                             [{"media_type": "VIDEO", "caption": "Maomao #animation #meme #anime #theapothecarydiaries"},
                              {"media_type": "VIDEO", "caption": "Lakan #anime #maomao"}])
    assert not ok
    # Real horror / animation / folklore creators -> ACCEPTED (even when NOT curated!)
    ok, _ = is_niche_account("haunted_haveli_3d", {"name": "Haunted Haveli", "biography": "3D Hindi Horror Stories", "followers_count": 48_000},
                             [{"media_type": "VIDEO", "caption": "पिशाचिनी की कहानी भाग 2 के लिए FOLLOW करो #hindihorror"}])
    assert ok
    ok, _ = is_niche_account("stickmotion.anim", {"name": "StickMotion", "biography": "Animated stories", "followers_count": 150_000},
                             [{"media_type": "VIDEO", "caption": "Everyone got the text except me part 1 #animation #storytime"}])
    assert ok


def test_extract_part_number_english_and_hindi():
    from src.trends import extract_part_number
    assert extract_part_number("Everyone got the text except me part 1 #animation") == 1
    assert extract_part_number("Everyone got the text except me part 3") == 3
    assert extract_part_number("Part 2: The door opened. Follow for Part 3!") == 2
    assert extract_part_number("The stranger knocked. Follow for Part 2!") == 1
    assert extract_part_number("पूरे गाँव की थाली में माँस था… भाग 2 के लिए FOLLOW करो katha.lok.hindi") == 1
    assert extract_part_number("अम्मा राख बन गई… भाग 3 के लिए FOLLOW करो") == 2
    assert extract_part_number("भाग 5 के लिए FOLLOW करो") == 4
    assert extract_part_number("भाग ३ | डरावनी रात") == 3
    assert extract_part_number("अंतिम भाग | पिशाचों का गाँव") == 99
    assert extract_part_number("$10,000,000 or save the cleaner?") is None


def test_order_series_parts_and_favourites_preserve_part_1_to_4():
    from src.trends import order_series_parts, merge_today_favourites
    # Hindi series (@katha.lok.hindi): Part 2 scored highest, Part 1/3/4 also in all_items
    p1 = {"id": "k1", "source": "@katha.lok.hindi", "score": 500, "rank_score": 500,
          "permalink": "https://www.instagram.com/reel/P1/", "timestamp": ts(96),
          "caption": "पूरे गाँव की थाली में माँस था… अम्मा रोटी पिशाच\nभाग 2 के लिए FOLLOW करो #hindihorror"}
    p2 = {"id": "k2", "source": "@katha.lok.hindi", "score": 900, "rank_score": 900,
          "permalink": "https://www.instagram.com/reel/P2/", "timestamp": ts(72),
          "caption": "अम्मा राख बन गई… रोटी पिशाच\nभाग 3 के लिए FOLLOW करो #hindihorror"}
    p3 = {"id": "k3", "source": "@katha.lok.hindi", "score": 400, "rank_score": 400,
          "permalink": "https://www.instagram.com/reel/P3/", "timestamp": ts(48),
          "caption": "गाँव का कुआँ… पिशाच\nभाग 4 के लिए FOLLOW करो #hindihorror"}
    # Interleaved unrelated Part 1 posted between Part 3 and Part 4 (real @katha.lok.hindi pattern!)
    other_p1 = {"id": "other1", "source": "@katha.lok.hindi", "score": 250, "rank_score": 250,
                "permalink": "https://www.instagram.com/reel/O1/", "timestamp": ts(36),
                "caption": "मेरी बीवी की लाश 7 साल पुरानी थी\nभाग 2 के लिए FOLLOW करो #hindihorror"}
    p4 = {"id": "k4", "source": "@katha.lok.hindi", "score": 300, "rank_score": 300,
          "permalink": "https://www.instagram.com/reel/P4/", "timestamp": ts(24),
          "caption": "अम्मा राख बन गई… पर उसी रात किसी ने फिर से रोटी बनाई\nभाग 5 के लिए FOLLOW करो #hindihorror"}
    standalone = {"id": "z1", "source": "@zackdfilms", "score": 600, "rank_score": 600,
                  "permalink": "https://www.instagram.com/reel/Z1/", "timestamp": ts(10),
                  "caption": "What happens if you hold your breath?"}

    # Even if only Part 2 and standalone made `top`, Part 1, 2, 3, 4 are assembled strictly in 1->2->3->4 order
    # without getting hijacked by the interleaved unrelated Part 1!
    ordered = order_series_parts([p2, standalone], [p1, p2, p3, other_p1, p4, standalone], seen_ids=set(), max_total=12, now=NOW)
    assert [x["id"] for x in ordered] == ["k1", "k2", "k3", "k4", "z1"]
    assert [x.get("series_part") for x in ordered[:4]] == [1, 2, 3, 4]

    # merge_today_favourites MUST preserve 1->2->3->4 even though P2 has higher rank_score than P1!
    fav_data = {}
    urls = merge_today_favourites(fav_data, ordered, NOW)
    assert urls == [
        "https://www.instagram.com/reel/P1/",
        "https://www.instagram.com/reel/P2/",
        "https://www.instagram.com/reel/P3/",
        "https://www.instagram.com/reel/P4/",
        "https://www.instagram.com/reel/Z1/",
    ]

    # English titled series: Part 1 already seen -> outputs Part 2 -> Part 3 in order
    e1 = {"id": "e1", "source": "@stickmotion.anim", "score": 100, "rank_score": 100,
          "permalink": "https://www.instagram.com/reel/E1/", "timestamp": ts(72),
          "caption": "Everyone got the text except me part 1 #animation"}
    e2 = {"id": "e2", "source": "@stickmotion.anim", "score": 200, "rank_score": 200,
          "permalink": "https://www.instagram.com/reel/E2/", "timestamp": ts(48),
          "caption": "Everyone got the text except me part 2 #animation"}
    e3 = {"id": "e3", "source": "@stickmotion.anim", "score": 500, "rank_score": 500,
          "permalink": "https://www.instagram.com/reel/E3/", "timestamp": ts(24),
          "caption": "Everyone got the text except me part 3 #animation"}
    ordered_e = order_series_parts([e3], [e1, e2, e3], seen_ids={"e1"}, max_total=10, now=NOW)
    assert [x["id"] for x in ordered_e] == ["e2", "e3"]


def test_ai_judge_failure_fails_closed_to_curated_creators_only(monkeypatch):
    import src.trends as tr

    class MixedIG(FakeIG):
        def hashtag_id(self, name):
            return None

        def business_discovery(self, username, limit=18):
            if username == "curated_horror":
                return {"name": "Curated Horror", "biography": "3D Horror", "followers_count": 50_000,
                        "media": {"data": [{"id": "c1", "media_product_type": "REELS", "like_count": 5000,
                                            "comments_count": 90, "caption": "Night shift horror #horror",
                                            "permalink": "https://www.instagram.com/reel/CUR1/", "timestamp": ts(5)}]}}
            if username == "random_disc_anim":
                return {"name": "Random Anim", "biography": "Animated stories", "followers_count": 50_000,
                        "media": {"data": [{"id": "d1", "media_product_type": "REELS", "like_count": 90_000,
                                            "comments_count": 900, "caption": "Random story #animation",
                                            "permalink": "https://www.instagram.com/reel/DISC1/", "timestamp": ts(5)}]}}
            raise RuntimeError("code=110")

    def boom(*a, **k):
        raise RuntimeError("Gemini cascade failed (HTTP 503)")

    monkeypatch.setattr(tr, "ai_curate_and_rerank", boom)
    cfg = Config(pages={"page1": PageConfig("page1", "P", [])}, telegram_user_id=1,
                 gemini_api_key="fake-key",
                 trends={"seed_hashtags": [], "competitors": ["curated_horror"], "top_n": 5, "max_per_account": 0})
    data = {"discovered_competitors": ["random_disc_anim"], "dynamic_seeds": ["horror"],
            "dynamic_seeds_at": NOW.isoformat(), "ai_discovery_at": NOW.isoformat()}
    out = run_trends(cfg, MixedIG(), FakeTG(), NOW, data)
    # Fail-closed: ONLY curated_horror survived when AI Judge raised 503!
    assert [x["id"] for x in out["top"]] == ["c1"]
