"""Tests for the Active Internet-Scraping Viral Growth Intelligence Engine."""
from __future__ import annotations

import json

from src.growth_intel import (
    _parse_rss_or_atom,
    format_intel_telegram,
    rank_heroes_live,
    score_reel_prepublish,
    sync_memory_backlog,
)


def test_parse_rss_and_atom_feeds():
    rss = b"""<?xml version="1.0"?>
    <rss version="2.0"><channel>
      <item>
        <title>Vaibhav Sooryavanshi makes history with explosive India debut</title>
        <description>&lt;b&gt;Emotional father struggle&lt;/b&gt; in Bihar</description>
        <link>https://example.com/1</link>
      </item>
    </channel></rss>"""
    items = _parse_rss_or_atom(rss, "gnews_emotional")
    assert len(items) == 1
    assert "Vaibhav Sooryavanshi" in items[0]["title"]
    assert "<b>" not in items[0]["summary"]

    atom = b"""<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <title>India Women vs SA Women Thriller</title>
        <link href="https://youtube.com/watch?v=abc"/>
      </entry>
    </feed>"""
    entries = _parse_rss_or_atom(atom, "yt_cricbuzz")
    assert len(entries) == 1
    assert entries[0]["url"] == "https://youtube.com/watch?v=abc"


def test_rank_heroes_live_prioritizes_surging_low_saturation_over_stale_legends():
    scraped = {
        "cricket_articles": [
            {
                "source": "gnews_emotional",
                "title": "Vaibhav Sooryavanshi father sacrifice story goes viral after historic India debut",
                "summary": "emotional journey from Bihar village",
                "emotional_hits": ["father", "sacrifice", "debut", "history", "emotional"],
            },
            {
                "source": "indian_express",
                "title": "Vaibhav Sooryavanshi breaks youngest record in India shirt",
                "summary": "historic milestone",
                "emotional_hits": ["youngest", "record", "historic"],
            },
            {
                "source": "ndtv_cricket",
                "title": "Renuka Thakur shines in IND vs SA Women T20I",
                "summary": "emotional journey after father loss",
                "emotional_hits": ["emotional", "father", "journey"],
            },
        ],
        "google_trends_in": ["Vaibhav Sooryavanshi India debut"],
    }
    wiki_stats = {
        "Vaibhav Sooryavanshi": {"views_7d": 48000, "prev_7d": 12000, "velocity_x": 3.8},
        "Renuka Thakur": {"views_7d": 14000, "prev_7d": 4000, "velocity_x": 2.4},
        "Sachin Tendulkar": {"views_7d": 22000, "prev_7d": 22000, "velocity_x": 1.0},
    }
    ranked = rank_heroes_live(scraped, wiki_stats, produced_heroes={"rinku singh", "rohit sharma"})
    unprod = [r for r in ranked if not r["already_produced"]]
    assert unprod[0]["hero"] == "Vaibhav Sooryavanshi"
    assert unprod[0]["viral_score"] >= 85
    vaibhav_rank = next(i for i, r in enumerate(unprod) if r["hero"] == "Vaibhav Sooryavanshi")
    sachin_rank = next(i for i, r in enumerate(unprod) if r["hero"] == "Sachin Tendulkar")
    assert vaibhav_rank < sachin_rank


def test_prepublish_viral_gatekeeper_ships_strong_option_b_and_kills_bad_scripts():
    good = score_reel_prepublish(
        hero="Mithali Raj",
        script=(
            "Bahut soti thi. Isliye papa cricket le gaye. "
            "Uska sapna toh dance tha — Bharatanatyam. "
            "Papa bhai ke camp mein use bhi le jaate. "
            "Coach ne dekha. Bole ye ek din India khelegi. "
            "Ab ek hi chunna tha — dance ya cricket? "
            "Usne ghungroo utaar diye aur aankhein pochhin. "
            "Papa ne promotion chhoda. Maa ne naukri chhod di. "
            "Phir coach ek haadse mein chale gaye. "
            "Par unki kahi baat sach nikli. "
            "Solah saal mein India, pehle match mein shatak. "
            "Unnis saal mein do sau chaudah, world record banaya. "
            "Do baar World Cup final, dono baar haar. "
            "Woh retire ho gayi. Trophy shelf khaali reh gayi. "
            "Phir 2025 aaya. India ne World Cup jeeta. "
            "Nayi team ne woh cup uske haath mein rakh diya. "
            "Naam — Mithali Raj! "
            "Ghungroo toh chhoot gaye the, par taal bat mein reh gayi thi."
        ),
        top_strips=[
            "NEEND", "DANCE?", "CAMP", "PROPHECY",
            "CHUNNA THA", "GHUNGROO", "TYAAG", "HAADSA",
            "UMEED", "16 SAAL", "214", "2005 HAAR",
            "2017 HAAR", "RETIRE", "2025", "JEET",
            "MITHALI RAJ", "TAAL",
        ],
        caption=(
            "Ghungroo utaar kar bat uthaya, 2 baar final haari par haar nahi maani.\n"
            "2025 mein nayi team ne woh trophy usi ke haath mein rakh di.\n\n"
            "Yeh us beti ya dost ko bhejo jo apna sapna chupchaap jeeti hai. ❤️\n"
            "Kal Renuka Thakur ki asli kahani — follow kar lo 👇\n\n"
            "#MithaliRaj #TeamIndia #CricketStory #OriginStory #WomenInBlue"
        ),
        first_comment="Aapke papa ya maa ne aapke sapne ke liye kaunsa bada sacrifice kiya hai? 👇",
    )
    assert good["verdict"] == "SHIP"
    assert good["score"] >= 85
    assert good["blockers"] == []

    # Verify in-video begging ('BHEJO' inside top_strips) is flagged for upgrade to caption-only CTA
    with_beg = score_reel_prepublish(
        hero="Mithali Raj",
        script=(
            "Bahut soti thi. Isliye papa cricket le gaye. "
            "Uska sapna toh dance tha — Bharatanatyam. "
            "Papa bhai ke camp mein use bhi le jaate. "
            "Coach ne dekha. Bole ye ek din India khelegi. "
            "Ab ek hi chunna tha — dance ya cricket? "
            "Usne ghungroo utaar diye aur aankhein pochhin. "
            "Papa ne promotion chhoda. Maa ne naukri chhod di. "
            "Phir coach ek haadse mein chale gaye. "
            "Par unki kahi baat sach nikli. "
            "Solah saal mein India, pehle match mein shatak. "
            "Unnis saal mein do sau chaudah, world record banaya. "
            "Do baar World Cup final, dono baar haar. "
            "Woh retire ho gayi. Trophy shelf khaali reh gayi. "
            "Phir 2025 aaya. India ne World Cup jeeta. "
            "Nayi team ne woh cup uske haath mein rakh diya. "
            "Naam — Mithali Raj! "
            "Ghungroo toh chhoot gaye the, par taal bat mein reh gayi thi."
        ),
        top_strips=["DANCE?", "HAAR", "2025", "MITHALI RAJ", "DOST KO BHEJO"],
        caption=(
            "Ghungroo utaar kar bat uthaya, 2 baar final haari par haar nahi maani.\n"
            "2025 mein nayi team ne woh trophy usi ke haath mein rakh di.\n\n"
            "Yeh us beti ya dost ko bhejo jo apna sapna chupchaap jeeti hai. ❤️\n"
            "Kal Renuka Thakur ki asli kahani — follow kar lo 👇\n\n"
            "#MithaliRaj #TeamIndia #CricketStory #OriginStory #WomenInBlue"
        ),
        first_comment="Aapke papa ya maa ne aapke sapne ke liye kaunsa bada sacrifice kiya hai? 👇",
    )
    assert with_beg["breakdown"]["dm_share_trigger"] < good["breakdown"]["dm_share_trigger"]
    assert any("in-video" in u.lower() for u in with_beg["upgrades"])

    # Bad script: vague banned opener + early name spoiler + unfilled [Next Hero] + zero DM share trigger
    bad = score_reel_prepublish(
        hero="Virat Kohli",
        script="Raat teen baje phone baja, sab khatam ho gaya. Virat Kohli ne 90 run maare. Mehnat rang laati hai.",
        top_strips=["VIRAT KOHLI STORY", "THE END"],
        caption="Great innings! Kal [Next Hero] ki kahani.\n\n#viralreels #explorepage #cricket",
        first_comment="Nice video!",
    )
    assert bad["verdict"] == "KILL"
    assert len(bad["blockers"]) >= 3


def test_sync_memory_backlog_and_telegram_brief(tmp_path):
    mem_path = tmp_path / "channel_memory.json"
    mem_path.write_text(
        json.dumps({
            "produced": [{"hero": "Rinku Singh"}],
            "backlog": [{"priority": 1, "hero": "Sachin Tendulkar", "hook_seed": "old seed"}],
        }),
        encoding="utf-8",
    )
    ranked = [
        {
            "hero": "Vaibhav Sooryavanshi",
            "viral_score": 92,
            "already_produced": False,
            "sub_niche": "breakout_prodigy",
            "why_now": "LIVE on Google Trends India · 4 live articles",
            "top_headlines": ["Vaibhav Sooryavanshi creates history on debut"],
            "hook_seed": "Bihar ke chhote gaon se itihaas!",
        },
        {
            "hero": "Sachin Tendulkar",
            "viral_score": 38,
            "already_produced": False,
            "sub_niche": "classic_legend",
            "why_now": "evergreen",
            "top_headlines": [],
            "hook_seed": "old seed",
        },
    ]
    res = sync_memory_backlog(mem_path, ranked)
    assert res["synced"] is True
    assert "Vaibhav Sooryavanshi" in res["added_new_heroes"]
    assert res["top_5"][0] == "Vaibhav Sooryavanshi"

    bp = {
        "scrape_summary": {"total_cricket_items": 310, "total_algo_items": 42, "sources_ok": 12, "sources_total": 13},
        "own_channel_autopsy": {"status": "ok", "followers": 5, "avg_watch_s": 11.1, "like_per_reach_pct": 3.5, "send_per_reach_pct": 0.0, "bottlenecks": ["0 DM shares"]},
        "competitor_autopsy": {"status": "ok", "winning_sub_niche": "women_in_blue", "women_avg_comments": 56.9, "men_avg_comments": 19.2},
        "top_opportunities": ranked,
    }
    msg = format_intel_telegram(bp)
    assert "Vaibhav Sooryavanshi" in msg and "92/100" in msg and "Sends/Reach" in msg
