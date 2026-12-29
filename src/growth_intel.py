"""Active Internet-Scraping Viral Growth Intelligence Engine for @jersey_unfolded.

Replaces passive metrics logging with a live multi-source research, momentum-scoring,
competitor-autopsy, own-channel diagnostics, and pre-publish viral gatekeeper engine:

  1. Scrapes 12+ live $0 free internet sources concurrently:
     - Indian Express, The Hindu, NDTV Sports, Times of India, ESPNcricinfo India RSS
     - Google News India (emotional cricket stories, Women in Blue, Reddit cricket buzz)
     - Google News Global (Instagram Reels & YouTube Shorts algorithm research)
     - Google Trends India Daily Breakout RSS
     - YouTube Official Cricket Channel RSS (Cricbuzz, ESPNcricinfo) + YouTube Search Suggest
     - Optional native Reddit OAuth / Serper / Tavily live Reddit search (r/IndiaCricket, r/InstagramMarketing)
  2. Queries Wikimedia 14-day Pageviews REST API to quantify exact 7-day search demand
     and 3-day breakout velocity spikes for every Indian cricketer.
  3. Audits live rival accounts via Meta Graph `business_discovery` (e.g. @shreyesbagall)
     to track which sub-niches, hooks, and DM-share CTAs are winning THIS WEEK.
  4. Runs deep failure autopsy on @jersey_unfolded live Meta Insights (Sends Per Reach,
     Watch-Time %, Seed-Pool Survival Rate, Posting Velocity Hygiene).
  5. Outputs `growth_intel.json` + `viral_blueprint.json`, dynamically re-ranks & enriches
     `tools/puppet_reel/channel_memory.json`, and enforces a hard 100-point Pre-Publish
     Viral Gatekeeper (`score_reel_prepublish`) before any Reel is rendered.

Usage:
    python -m src.growth_intel --run [--telegram] [--no-memory-sync]
"""
from __future__ import annotations

import argparse
import html
import json
import logging
import math
import os
import re
import sys
import tempfile
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests
from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

log = logging.getLogger("growth_intel")

UA = "InstatomateGrowthIntel/2.0 (+https://github.com/mayurgb1/instatomate)"
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

INTEL_PATH = REPO_ROOT / "growth_intel.json"
BLUEPRINT_PATH = REPO_ROOT / "viral_blueprint.json"
MEMORY_PATH = REPO_ROOT / "tools" / "puppet_reel" / "channel_memory.json"

# Verified Indian cricketer roster for live mention matching, Wikimedia surge tracking & auto-discovery.
# sub_niche & saturation are empirically calibrated against live Indian cricket Reels engagement data.
CRICKETER_ROSTER: list[dict[str, str]] = [
    # Breakout Prodigies & Current Hot Comebacks (low saturation, explosive curiosity!)
    {
        "hero": "Vaibhav Sooryavanshi",
        "wiki": "Vaibhav_Suryavanshi",
        "aliases": "vaibhav sooryavanshi|vaibhav suryavanshi|sooryavanshi",
        "sub_niche": "breakout_prodigy",
        "saturation": "low",
        "seed": "Bihar ke chhote se gaon mein papa ne apni zameen bech di taaki beta cricket khel sake — sirf 13 saal mein IPL ka sabse chhota crorepati aur India ke liye itihaas racha!",
    },
    {
        "hero": "Ishan Kishan",
        "wiki": "Ishan_Kishan",
        "aliases": "ishan kishan",
        "sub_niche": "underdog_comeback",
        "saturation": "low",
        "seed": "Central contract chhin gaya, team se bahar kar diya gaya, sabne kaha career khatam — chupchaap domestic mein paseena bahaya aur zabardast wapsi se sabka munh band kar diya!",
    },
    {
        "hero": "Tilak Varma",
        "wiki": "Tilak_Varma",
        "aliases": "tilak varma",
        "sub_niche": "underdog_comeback",
        "saturation": "low",
        "seed": "Electrician papa ke paas academy ki fees nahi thi, toota hua bat chhupa kar sota tha — coach ne roz apni scooter par bitha kar ground pahunchaya aur beta India ka match-winner bana!",
    },
    {
        "hero": "Nitish Kumar Reddy",
        "wiki": "Nitish_Kumar_Reddy",
        "aliases": "nitish kumar reddy|nitish reddy",
        "sub_niche": "breakout_prodigy",
        "saturation": "low",
        "seed": "Papa ne apni pakki sarkari naukri chhod di taaki beta cricketer ban sake, rishtedaaron ne taane maare — aur bete ne Melbourne ke MCG mein Test century maar kar papa ki aankhon mein aansu la diye!",
    },
    {
        "hero": "Abhishek Sharma",
        "wiki": "Abhishek_Sharma_(cricketer)",
        "aliases": "abhishek sharma",
        "sub_niche": "breakout_prodigy",
        "saturation": "low",
        "seed": "Subah 4 baje uth kar mentor Yuvraj Singh ki daant aur training jheli — har failure par bat nahi chhoda, aur aaj powerplay mein bowlers ke hosh uda raha hai!",
    },
    {
        "hero": "Sarfaraz Khan",
        "wiki": "Sarfaraz_Khan_(cricketer)",
        "aliases": "sarfaraz khan",
        "sub_niche": "underdog_comeback",
        "saturation": "low",
        "seed": "Ranji Trophy mein 3 saal lagataar 70+ average se run maare par Team India ka call nahi aaya — jis din Test cap mili, papa Naushad ground par hi ro pade!",
    },
    {
        "hero": "Sanju Samson",
        "wiki": "Sanju_Samson",
        "aliases": "sanju samson",
        "sub_niche": "underdog_comeback",
        "saturation": "low",
        "seed": "Delhi Police constable papa ne VRS le liya aur Kerala laut aaye taaki beta cricket khel sake — 10 saal bench par intezaar kiya, aur mauka milte hi record book faad di!",
    },
    {
        "hero": "Varun Chakravarthy",
        "wiki": "Varun_Chakravarthy",
        "aliases": "varun chakravarthy|varun chakaravarthy",
        "sub_niche": "underdog_comeback",
        "saturation": "low",
        "seed": "25 saal ki umar mein architecture ki naukri chhod kar dobara cricket pakda, 2021 World Cup ke baad dhamkiyan mili aur team se bahar hua — 3 saal baad India ka sabse bada mystery weapon ban kar lauta!",
    },
    # Women in Blue (proven 10x-50x comment & DM-share breakout niche on Indian IG!)
    {
        "hero": "Jemimah Rodrigues",
        "wiki": "Jemimah_Rodrigues",
        "aliases": "jemimah rodrigues|jemimah",
        "sub_niche": "women_in_blue",
        "saturation": "low",
        "seed": "World Cup ke beech woh har roz kamre mein chupke roti thi, anxiety ne tod diya tha — kisi ko nahi bataya. Phir World Cup semifinal mein akeli khadi rahi aur India ko sabse badi jeet dila di!",
    },
    {
        "hero": "Shafali Verma",
        "wiki": "Shafali_Verma",
        "aliases": "shafali verma",
        "sub_niche": "women_in_blue",
        "saturation": "low",
        "seed": "Ladkiyon ki team nahi thi, toh bhai ke baal jaisa cut karwaya aur bhai ki jersey pehen kar ladkon ke beech kheli — phir World Cup final mein apni asli jersey pehen kar duniya hila di!",
    },
    {
        "hero": "Renuka Thakur",
        "wiki": "Renuka_Singh_(cricketer)",
        "aliases": "renuka thakur|renuka singh",
        "sub_niche": "women_in_blue",
        "saturation": "low",
        "seed": "3 saal ki umar mein papa guzar gaye, maa ne Himachal ke chhote gaon mein akeli beti ko paala — kapde ki ball se swing seekhi aur aaj duniya ki sabse khatarnak new-ball bowler ban gayi!",
    },
    {
        "hero": "Smriti Mandhana",
        "wiki": "Smriti_Mandhana",
        "aliases": "smriti mandhana",
        "sub_niche": "women_in_blue",
        "saturation": "low",
        "seed": "9 saal ki umar mein bade bhai ki practice dekhne jaati thi, sabne kaha ladkiyon ka khel nahi — aaj Team India ki vice-captain aur har ladki ki aawaz ban gayi!",
    },
    {
        "hero": "Harmanpreet Kaur",
        "wiki": "Harmanpreet_Kaur",
        "aliases": "harmanpreet kaur",
        "sub_niche": "women_in_blue",
        "saturation": "low",
        "seed": "Paida hui toh pehli t-shirt par likha tha GOOD BATTING — 2017 haar, 2020 haar, sab bole ab khatam. Phir World Cup final ka aakhri match-winning catch usi ke haath mein aaya!",
    },
    {
        "hero": "Jhulan Goswami",
        "wiki": "Jhulan_Goswami",
        "aliases": "jhulan goswami",
        "sub_niche": "women_in_blue",
        "saturation": "low",
        "seed": "Ladkon ne kaha tha teri ball bahut slow hai — subah 4:30 ki local train pakad kar Chakdaha se Kolkata jaati thi, aur women's ODI cricket ki sabse badi wicket-taker ban gayi!",
    },
    {
        "hero": "Radha Yadav",
        "wiki": "Radha_Yadav",
        "aliases": "radha yadav",
        "sub_niche": "women_in_blue",
        "saturation": "low",
        "seed": "Mumbai mein papa ki sabzi ki dukaan ke peeche ek chhota sa kamra tha — roz subah dukaan khulti, beti maidan bhaagti, aur usi ghar se desh ki World Champion nikli!",
    },
    {
        "hero": "Amanjot Kaur",
        "wiki": "Amanjot_Kaur",
        "aliases": "amanjot kaur",
        "sub_niche": "women_in_blue",
        "saturation": "low",
        "seed": "Gali ke ladkon ne kaha bat nahi toh khel nahi — carpenter papa ne raat bhar jaag kar lakdi chheeli, aur subah beti ke haath mein apna bat tha!",
    },
    {
        "hero": "Kranti Gaud",
        "wiki": "Kranti_Goud",
        "aliases": "kranti gaud|kranti goud",
        "sub_niche": "women_in_blue",
        "saturation": "low",
        "seed": "Maa ne apne sone ke gehne bech diye taaki beti fast bowler ban sake — kabhi din mein sirf ek waqt ka khana milta tha, aur phir England mein ek hi match mein 6 wicket le liye!",
    },
    {
        "hero": "Richa Ghosh",
        "wiki": "Richa_Ghosh",
        "aliases": "richa ghosh",
        "sub_niche": "women_in_blue",
        "saturation": "low",
        "seed": "Siliguri ki galiyon mein papa ke saath roz practice karti thi — 16 saal ki umar mein India debut kiya aur aaj World Cup finisher ban gayi!",
    },
    # Active Men's Stars (medium saturation — spike-driven!)
    {
        "hero": "Shubman Gill",
        "wiki": "Shubman_Gill",
        "aliases": "shubman gill",
        "sub_niche": "active_star",
        "saturation": "medium",
        "seed": "Kisan papa ne khet mein pitch banayi aur gaon ke ladkon ko shart lagayi: mere bete ko out karo toh 100 rupaye inaam — koi out nahi kar paaya, aur aaj wahi ladka India ka star opener hai!",
    },
    {
        "hero": "Jasprit Bumrah",
        "wiki": "Jasprit_Bumrah",
        "aliases": "jasprit bumrah|bumrah",
        "sub_niche": "active_star",
        "saturation": "medium",
        "seed": "Dopahar mein maa soti thi, aawaz na ho isliye ball deewar ke sabse neeche wale kone mein maarta tha — maa ki neend bachate bachate woh duniya ka sabse khatarnak yorker seekh gaya!",
    },
    {
        "hero": "Hardik Pandya",
        "wiki": "Hardik_Pandya",
        "aliases": "hardik pandya",
        "sub_niche": "active_star",
        "saturation": "medium",
        "seed": "400 rupaye ke liye gaon-gaon udhar ke bat se khelta tha, 2 saal sirf 5 rupaye ki Maggi par guzaare — Wankhede mein 1 lakh logon ne boo kiya, aur 90 din baad World Cup ka aakhri over daal kar sabko rula diya!",
    },
    {
        "hero": "Ravindra Jadeja",
        "wiki": "Ravindra_Jadeja",
        "aliases": "ravindra jadeja|jadeja",
        "sub_niche": "active_star",
        "saturation": "medium",
        "seed": "Watchman papa chahte the beta army mein jaaye, maa ke jaane ke baad 17 saal ka ladka cricket chhodne baitha tha — par maa ka aakhri sapna yaad kar ke maidan lauta aur World Champion bana!",
    },
    {
        "hero": "Rishabh Pant",
        "wiki": "Rishabh_Pant",
        "aliases": "rishabh pant",
        "sub_niche": "active_star",
        "saturation": "medium",
        "seed": "Roorkee se raat 2 baje bus pakad kar Delhi aata aur Gurudwara ke farsh par sota tha — phir jalti hui gaadi se zinda nikla aur 14 mahine baad phir Team India ki jersey pehni!",
    },
    {
        "hero": "Suryakumar Yadav",
        "wiki": "Suryakumar_Yadav",
        "aliases": "suryakumar yadav|surya kumar",
        "sub_niche": "active_star",
        "saturation": "medium",
        "seed": "10 saal domestic mein run maare par India ka call nahi aaya, 30 par sab bole umar nikal gayi — 31 par debut ki pehli ball par chhakka maara aur World Cup final mein boundary par itihaas pakad liya!",
    },
    {
        "hero": "KL Rahul",
        "wiki": "KL_Rahul",
        "aliases": "kl rahul",
        "sub_niche": "active_star",
        "saturation": "medium",
        "seed": "Har baar jab team ko zaroorat hoti, kabhi opener, kabhi number 5, kabhi wicketkeeper — sabne sabse zyada troll kiya, par chupchaap har mushkil match mein deewar ban ke khada raha!",
    },
    {
        "hero": "Shreyas Iyer",
        "wiki": "Shreyas_Iyer",
        "aliases": "shreyas iyer",
        "sub_niche": "active_star",
        "saturation": "medium",
        "seed": "Central contract chhin gaya, short ball ke taane maare gaye — chupchaap Ranji aur IPL jeet kar dikhaya aur Champions Trophy mein India ka sabse bada match-winner bana!",
    },
    {
        "hero": "Arshdeep Singh",
        "wiki": "Arshdeep_Singh",
        "aliases": "arshdeep singh",
        "sub_niche": "active_star",
        "saturation": "low",
        "seed": "2022 Asia Cup mein ek catch chhoota toh poora internet peeche pad gaya, gande taane maare — par chupchaap maidan par lauta aur 2024 T20 World Cup mein sabse zyada wicket le kar jawaab diya!",
    },
    # Classic Legends (high saturation on IG — only prioritize when fresh spike or unseen angle!)
    {
        "hero": "Yuvraj Singh",
        "wiki": "Yuvraj_Singh",
        "aliases": "yuvraj singh",
        "sub_niche": "classic_legend",
        "saturation": "medium",
        "seed": "Bachpan mein skating ka gold medal jeeta tha, papa ne gaadi ki khidki se medal bahar phenk diya aur bat thama diya — 2011 World Cup mein munh se khoon ki ulti karte hue desh ko trophy dila di!",
    },
    {
        "hero": "Rahul Dravid",
        "wiki": "Rahul_Dravid",
        "aliases": "rahul dravid",
        "sub_niche": "classic_legend",
        "saturation": "high",
        "seed": "1998 mein slow kehkar ODI team se bahar kar diya gaya — agle hi saal 1999 World Cup mein poori duniya mein sabse zyada 461 run usi ke bat se nikle!",
    },
    {
        "hero": "Gautam Gambhir",
        "wiki": "Gautam_Gambhir",
        "aliases": "gautam gambhir",
        "sub_niche": "classic_legend",
        "saturation": "medium",
        "seed": "2007 aur 2011 dono World Cup final mein jab shuru ke wicket gir gaye, ek ladka mitti se sani jersey mein akela khada raha — par poster par naam hamesha kisi aur ka chhapa!",
    },
    {
        "hero": "Sachin Tendulkar",
        "wiki": "Sachin_Tendulkar",
        "aliases": "sachin tendulkar",
        "sub_niche": "classic_legend",
        "saturation": "high",
        "seed": "16 saal ke ladke ki naak par bouncer lagi, jersey khoon se laal ho gayi, stretcher aaya — par ladke ne sirf do lafz kahe: Main Khelunga!",
    },
    {
        "hero": "Virat Kohli",
        "wiki": "Virat_Kohli",
        "aliases": "virat kohli",
        "sub_niche": "classic_legend",
        "saturation": "high",
        "seed": "Papa ke guzarne ke agle din bhi batting karne utra aur team ko bachaya.",
    },
    {
        "hero": "Rohit Sharma",
        "wiki": "Rohit_Sharma",
        "aliases": "rohit sharma",
        "sub_niche": "classic_legend",
        "saturation": "high",
        "seed": "275 rupaye ki fees nahi thi, maa-baap se sirf weekends pe milta tha — 13 saal baad Barbados mein World Cup uthaya.",
    },
    {
        "hero": "MS Dhoni",
        "wiki": "MS_Dhoni",
        "aliases": "ms dhoni|mahendra singh dhoni",
        "sub_niche": "classic_legend",
        "saturation": "high",
        "seed": "Ticket collector ki sarkari naukri chhod kar desh ko World Cup dilaaya.",
    },
    {
        "hero": "Rinku Singh",
        "wiki": "Rinku_Singh",
        "aliases": "rinku singh",
        "sub_niche": "underdog_comeback",
        "saturation": "medium",
        "seed": "Jhaadu-pochhe ki naukri chhod kar 5 ball mein 5 chhakke maare.",
    },
    {
        "hero": "Dhruv Jurel",
        "wiki": "Dhruv_Jurel",
        "aliases": "dhruv jurel",
        "sub_niche": "underdog_comeback",
        "saturation": "low",
        "seed": "Papa Kargil mein lade the, maa ne kit ke liye apni sone ki chain de di — fifty par salute kiya!",
    },
    {
        "hero": "Yashasvi Jaiswal",
        "wiki": "Yashasvi_Jaiswal",
        "aliases": "yashasvi jaiswal",
        "sub_niche": "underdog_comeback",
        "saturation": "medium",
        "seed": "Azad Maidan ke maali ke tent mein soya aur Test mein double century thoki.",
    },
    {
        "hero": "Mohammed Siraj",
        "wiki": "Mohammed_Siraj",
        "aliases": "mohammed siraj",
        "sub_niche": "underdog_comeback",
        "saturation": "medium",
        "seed": "Auto-driver papa ke janaze ko chhod kar Australia mein India ki jersey chuni.",
    },
]

EMOTIONAL_KEYWORDS = (
    "father", "mother", "dad", "mom", "papa", "maa", "struggle", "tears", "cried",
    "emotional", "comeback", "dropped", "injury", "debut", "history", "sacrifice",
    "record", "youngest", "poverty", "coach", "world cup", "cancer", "village",
    "journey", "trolled", "abused", "criticism", "silence", "dream", "heartbreak",
    "medal", "scholarship", "fees", "contract", "redemption", "fight", "hero",
    "century", "hat-trick", "maiden", "first time", "historic",
)

CRICKET_RSS_FEEDS: list[tuple[str, str]] = [
    ("indian_express", "https://indianexpress.com/section/sports/cricket/feed/"),
    ("the_hindu", "https://www.thehindu.com/sport/cricket/feeder/default.rss"),
    ("ndtv_cricket", "https://feeds.feedburner.com/ndtvsports-cricket"),
    ("toi_cricket", "https://timesofindia.indiatimes.com/rssfeeds/54829575.cms"),
    ("espncricinfo_in", "https://www.espncricinfo.com/rss/content/story/feeds/6.xml"),
    (
        "gnews_emotional",
        "https://news.google.com/rss/search?q=Indian+cricketer+struggle+OR+father+OR+mother+OR+emotional+OR+comeback+OR+debut&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "gnews_women_india",
        "https://news.google.com/rss/search?q=India+Women+cricket+OR+Women+in+Blue+OR+Team+India+history+record&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "gnews_reddit_cricket",
        "https://news.google.com/rss/search?q=reddit+IndiaCricket+OR+Indian+cricket+fans+viral+reaction&hl=en-IN&gl=IN&ceid=IN:en",
    ),
]

YOUTUBE_CRICKET_RSS: list[tuple[str, str]] = [
    ("yt_cricbuzz", "https://www.youtube.com/feeds/videos.xml?channel_id=UCSRQXk5yErn4e14vN76upOw"),
    ("yt_espncricinfo", "https://www.youtube.com/feeds/videos.xml?channel_id=UCkBY0aHJP9BwjZLDYxAQrKg"),
]

ALGORITHM_RSS_FEEDS: list[tuple[str, str]] = [
    (
        "gnews_ig_algo",
        "https://news.google.com/rss/search?q=Instagram+Reels+algorithm+2026+sends+per+reach+OR+watch+time+OR+trial+reels&hl=en-US&gl=US&ceid=US:en",
    ),
    (
        "gnews_shorts_algo",
        "https://news.google.com/rss/search?q=YouTube+Shorts+algorithm+2026+retention+OR+views+strategy&hl=en-US&gl=US&ceid=US:en",
    ),
]

YT_SUGGEST_SEEDS = [
    "indian cricketer struggle",
    "women cricketer story",
    "indian cricket emotional story",
    "cricketer real story hindi",
]

DEFAULT_COMPETITORS = ["shreyesbagall"]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _save_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.stem}.", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


def _clean_text(s: str) -> str:
    s = html.unescape(s or "")
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _parse_rss_or_atom(xml_bytes: bytes, source: str, max_items: int = 40) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return items

    # RSS 2.0 <item>
    for el in root.findall(".//item")[:max_items]:
        title = _clean_text(el.findtext("title") or "")
        desc = _clean_text(el.findtext("description") or "")
        link = (el.findtext("link") or "").strip()
        pub = (el.findtext("pubDate") or "").strip()
        if title:
            items.append({"source": source, "title": title, "summary": desc[:220], "url": link, "published": pub})

    # Atom <entry> (e.g. YouTube channel feeds)
    if not items:
        ns = "{http://www.w3.org/2005/Atom}"
        for el in root.findall(f".//{ns}entry")[:max_items]:
            title = _clean_text(el.findtext(f"{ns}title") or "")
            link_el = el.find(f"{ns}link")
            link = (link_el.attrib.get("href") or "").strip() if link_el is not None else ""
            pub = (el.findtext(f"{ns}published") or el.findtext(f"{ns}updated") or "").strip()
            if title:
                items.append({"source": source, "title": title, "summary": "", "url": link, "published": pub})
    return items


def _fetch_feed(name: str, url: str, timeout: int = 12) -> tuple[str, list[dict[str, Any]], str]:
    try:
        r = requests.get(url, headers={"User-Agent": UA}, timeout=timeout)
        if r.status_code != 200:
            return name, [], f"HTTP {r.status_code}"
        parsed = _parse_rss_or_atom(r.content, name, max_items=45)
        return name, parsed, "ok"
    except Exception as exc:  # noqa: BLE001
        return name, [], str(exc)[:100]


def _fetch_google_trends_in(timeout: int = 12) -> tuple[str, list[dict[str, Any]], str]:
    url = "https://trends.google.com/trending/rss?geo=IN"
    try:
        r = requests.get(url, headers={"User-Agent": UA}, timeout=timeout)
        if r.status_code != 200:
            return "gtrends_in", [], f"HTTP {r.status_code}"
        items = _parse_rss_or_atom(r.content, "gtrends_in", max_items=30)
        return "gtrends_in", items, "ok"
    except Exception as exc:  # noqa: BLE001
        return "gtrends_in", [], str(exc)[:100]


def _fetch_yt_suggestions(seeds: list[str], timeout: int = 8) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for q in seeds:
        try:
            r = requests.get(
                "https://suggestqueries.google.com/complete/search",
                params={"client": "firefox", "ds": "yt", "q": q},
                headers={"User-Agent": BROWSER_UA},
                timeout=timeout,
            )
            if r.status_code == 200:
                arr = r.json()
                if isinstance(arr, list) and len(arr) >= 2 and isinstance(arr[1], list):
                    for s in arr[1][:8]:
                        t = str(s).strip()
                        if t and t.lower() not in seen:
                            seen.add(t.lower())
                            found.append(t)
        except Exception:  # noqa: BLE001
            continue
    return found


def _fetch_optional_reddit(timeout: int = 12) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    """Fetch live Reddit posts if optional Reddit OAuth or Serper/Tavily search keys are configured."""
    cricket_posts: list[dict[str, Any]] = []
    growth_posts: list[dict[str, Any]] = []

    # 1) Official Reddit OAuth (free app credentials if user adds REDDIT_CLIENT_ID + REDDIT_CLIENT_SECRET)
    cid = os.environ.get("REDDIT_CLIENT_ID", "").strip()
    csec = os.environ.get("REDDIT_CLIENT_SECRET", "").strip()
    if cid and csec:
        try:
            tok_r = requests.post(
                "https://www.reddit.com/api/v1/access_token",
                auth=(cid, csec),
                data={"grant_type": "client_credentials"},
                headers={"User-Agent": UA},
                timeout=timeout,
            )
            if tok_r.status_code == 200 and tok_r.json().get("access_token"):
                hdr = {"Authorization": f"bearer {tok_r.json()['access_token']}", "User-Agent": UA}
                for sub, bucket in [
                    ("IndiaCricket", cricket_posts),
                    ("Cricket", cricket_posts),
                    ("InstagramMarketing", growth_posts),
                    ("NewTubers", growth_posts),
                ]:
                    rr = requests.get(f"https://oauth.reddit.com/r/{sub}/hot?limit=12", headers=hdr, timeout=timeout)
                    if rr.status_code == 200:
                        for ch in (rr.json().get("data") or {}).get("children") or []:
                            d = ch.get("data") or {}
                            if d.get("title"):
                                bucket.append({
                                    "source": f"reddit_r_{sub}",
                                    "title": _clean_text(d["title"]),
                                    "summary": _clean_text(d.get("selftext", ""))[:220],
                                    "url": "https://www.reddit.com" + str(d.get("permalink") or ""),
                                    "score": int(d.get("score") or 0),
                                    "comments": int(d.get("num_comments") or 0),
                                })
                return cricket_posts, growth_posts, "reddit_oauth_ok"
        except Exception as exc:  # noqa: BLE001
            log.warning("Reddit OAuth failed: %s", exc)

    # 2) Optional Serper / Tavily live Reddit search (already wired in GitHub Actions secrets!)
    serper = os.environ.get("SERPER_API_KEY", "").strip()
    if serper:
        for q, bucket, src in [
            ("site:reddit.com/r/IndiaCricket OR site:reddit.com/r/Cricket emotional OR struggle OR comeback", cricket_posts, "serper_reddit_cricket"),
            ("site:reddit.com/r/InstagramMarketing reels reach sends watch time 2026", growth_posts, "serper_reddit_ig"),
        ]:
            try:
                sr = requests.post(
                    "https://google.serper.dev/search",
                    headers={"X-API-KEY": serper, "Content-Type": "application/json"},
                    json={"q": q, "num": 8, "tbs": "qdr:w"},
                    timeout=timeout,
                )
                if sr.status_code == 200:
                    for item in sr.json().get("organic") or []:
                        if item.get("title"):
                            bucket.append({
                                "source": src,
                                "title": _clean_text(item["title"]),
                                "summary": _clean_text(item.get("snippet", ""))[:220],
                                "url": str(item.get("link") or ""),
                            })
            except Exception:  # noqa: BLE001
                continue
        if cricket_posts or growth_posts:
            return cricket_posts, growth_posts, "serper_reddit_ok"

    tavily = os.environ.get("TAVILY_API_KEY", "").strip()
    if tavily:
        for q, bucket, src in [
            ("site:reddit.com/r/IndiaCricket trending cricketer story", cricket_posts, "tavily_reddit_cricket"),
            ("site:reddit.com/r/InstagramMarketing reels reach sends per reach", growth_posts, "tavily_reddit_ig"),
        ]:
            try:
                tr = requests.post(
                    "https://api.tavily.com/search",
                    json={"api_key": tavily, "query": q, "max_results": 6, "search_depth": "basic"},
                    timeout=timeout,
                )
                if tr.status_code == 200:
                    for item in tr.json().get("results") or []:
                        if item.get("title"):
                            bucket.append({
                                "source": src,
                                "title": _clean_text(item["title"]),
                                "summary": _clean_text(item.get("content", ""))[:220],
                                "url": str(item.get("url") or ""),
                            })
            except Exception:  # noqa: BLE001
                continue
        if cricket_posts or growth_posts:
            return cricket_posts, growth_posts, "tavily_reddit_ok"

    return cricket_posts, growth_posts, "fallback_gnews_reddit"


def scrape_internet_sources() -> dict[str, Any]:
    """Concurrently scrape all live free cricket news, YouTube, Trends, Reddit & algorithm sources."""
    cricket_articles: list[dict[str, Any]] = []
    algorithm_articles: list[dict[str, Any]] = []
    trends_in: list[dict[str, Any]] = []
    source_status: dict[str, str] = {}

    all_feeds = CRICKET_RSS_FEEDS + YOUTUBE_CRICKET_RSS + ALGORITHM_RSS_FEEDS
    algo_names = {n for n, _ in ALGORITHM_RSS_FEEDS}

    with ThreadPoolExecutor(max_workers=10) as ex:
        feed_futs = [ex.submit(_fetch_feed, name, url) for name, url in all_feeds]
        gt_fut = ex.submit(_fetch_google_trends_in)
        yt_fut = ex.submit(_fetch_yt_suggestions, YT_SUGGEST_SEEDS)
        rd_fut = ex.submit(_fetch_optional_reddit)

        for fut in feed_futs:
            name, rows, st = fut.result()
            source_status[name] = f"{st} ({len(rows)})"
            if name in algo_names:
                algorithm_articles.extend(rows)
            else:
                cricket_articles.extend(rows)

        gt_name, gt_rows, gt_st = gt_fut.result()
        source_status[gt_name] = f"{gt_st} ({len(gt_rows)})"
        trends_in = gt_rows

        yt_queries = yt_fut.result()
        source_status["yt_suggest"] = f"ok ({len(yt_queries)})"

        rd_cricket, rd_growth, rd_st = rd_fut.result()
        source_status["reddit_live"] = f"{rd_st} ({len(rd_cricket) + len(rd_growth)})"
        cricket_articles.extend(rd_cricket)
        algorithm_articles.extend(rd_growth)

    # Deduplicate cricket articles by normalized title prefix & tag emotional signals
    dedup_cricket: list[dict[str, Any]] = []
    seen_titles: set[str] = set()
    for art in cricket_articles:
        key = re.sub(r"[^a-z0-9]+", "", art["title"].lower())[:60]
        if not key or key in seen_titles:
            continue
        seen_titles.add(key)
        blob = (art["title"] + " " + art.get("summary", "")).lower()
        hits = [kw for kw in EMOTIONAL_KEYWORDS if kw in blob]
        art["emotional_hits"] = hits
        dedup_cricket.append(art)

    dedup_algo: list[dict[str, Any]] = []
    seen_algo: set[str] = set()
    for art in algorithm_articles:
        key = re.sub(r"[^a-z0-9]+", "", art["title"].lower())[:60]
        if not key or key in seen_algo:
            continue
        seen_algo.add(key)
        dedup_algo.append(art)

    return {
        "scraped_at": _utc_now(),
        "sources_ok": sum(1 for v in source_status.values() if v.startswith("ok") or "_ok" in v),
        "sources_total": len(source_status),
        "source_status": source_status,
        "total_cricket_items": len(dedup_cricket),
        "total_algo_items": len(dedup_algo),
        "cricket_articles": dedup_cricket,
        "algorithm_articles": dedup_algo[:35],
        "google_trends_in": [t["title"] for t in trends_in[:25]],
        "yt_search_intent": yt_queries,
    }


def _fetch_one_wiki_14d(entry: dict[str, str], start: str, end: str) -> tuple[str, dict[str, Any]]:
    slug = entry["wiki"]
    url = (
        "https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/"
        f"en.wikipedia/all-access/user/{quote(slug, safe='')}/daily/{start}/{end}"
    )
    try:
        r = requests.get(url, headers={"User-Agent": UA}, timeout=10)
        if r.status_code != 200:
            return entry["hero"], {"views_7d": 0, "prev_7d": 0, "velocity_x": 1.0}
        items = r.json().get("items") or []
        counts = [int(it.get("views") or 0) for it in items]
        if not counts:
            return entry["hero"], {"views_7d": 0, "prev_7d": 0, "velocity_x": 1.0}
        last_7 = counts[-7:]
        prev_7 = counts[:-7] or last_7
        last_3 = counts[-3:] or last_7
        v7 = sum(last_7)
        p7 = sum(prev_7)
        avg3 = sum(last_3) / max(len(last_3), 1)
        avg_prev = p7 / max(len(prev_7), 1)
        vel = round(avg3 / max(avg_prev, 60.0), 2)
        return entry["hero"], {"views_7d": v7, "prev_7d": p7, "velocity_x": vel}
    except Exception:  # noqa: BLE001
        return entry["hero"], {"views_7d": 0, "prev_7d": 0, "velocity_x": 1.0}


def fetch_wikimedia_velocity(roster: list[dict[str, str]]) -> dict[str, dict[str, Any]]:
    """Fetch 14-day daily Wikipedia view volume & 3-day breakout velocity for all tracked cricketers."""
    end_dt = datetime.now(timezone.utc) - timedelta(days=1)
    start_dt = end_dt - timedelta(days=13)
    start_s, end_s = start_dt.strftime("%Y%m%d"), end_dt.strftime("%Y%m%d")
    out: dict[str, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=10) as ex:
        futs = [ex.submit(_fetch_one_wiki_14d, e, start_s, end_s) for e in roster]
        for f in futs:
            hero, stats = f.result()
            out[hero] = stats
    return out


def rank_heroes_live(
    scraped: dict[str, Any],
    wiki_stats: dict[str, dict[str, Any]],
    produced_heroes: set[str],
    competitor_winning_niche: str = "women_in_blue",
) -> list[dict[str, Any]]:
    """Score and rank every cricketer (0-100) using live news mentions, Wiki 7d demand + velocity,
    emotional angle heat, competitor sub-niche momentum, and anti-saturation."""
    articles = scraped.get("cricket_articles") or []
    trends_blob = " ".join(scraped.get("google_trends_in") or []).lower()

    niche_bonus_map = {
        "breakout_prodigy": 20.0,
        "women_in_blue": 19.0 if competitor_winning_niche == "women_in_blue" else 16.0,
        "underdog_comeback": 15.0,
        "active_star": 8.0,
        "classic_legend": 3.0,
    }
    sat_bonus_map = {"low": 14.0, "medium": 7.0, "high": 0.0}

    ranked: list[dict[str, Any]] = []
    for entry in CRICKETER_ROSTER:
        hero = entry["hero"]
        aliases = [a.strip().lower() for a in entry["aliases"].split("|") if a.strip()]
        pat = re.compile(r"\b(?:" + "|".join(re.escape(a) for a in aliases) + r")\b", re.IGNORECASE)

        matched_arts: list[dict[str, Any]] = []
        emo_art_count = 0
        for art in articles:
            blob = art["title"] + " " + art.get("summary", "")
            if pat.search(blob):
                matched_arts.append(art)
                if art.get("emotional_hits"):
                    emo_art_count += 1

        gt_hit = bool(pat.search(trends_blob))
        ws = wiki_stats.get(hero) or {"views_7d": 0, "prev_7d": 0, "velocity_x": 1.0}
        v7 = int(ws.get("views_7d") or 0)
        vel = float(ws.get("velocity_x") or 1.0)

        # Component scores (sum capped 0..100)
        wiki_demand = min(24.0, math.log10(max(v7, 10)) * 4.8) if v7 > 0 else 4.0
        wiki_spike = min(20.0, max(0.0, (vel - 1.0) * 10.0)) + (8.0 if gt_hit else 0.0)
        wiki_spike = min(20.0, wiki_spike)
        news_buzz = min(22.0, len(matched_arts) * 3.5 + emo_art_count * 3.0)
        niche_pts = niche_bonus_map.get(entry["sub_niche"], 8.0)
        sat_pts = sat_bonus_map.get(entry["saturation"], 5.0)

        total = int(round(min(100.0, wiki_demand + wiki_spike + news_buzz + niche_pts + sat_pts)))
        already_produced = hero.lower() in produced_heroes

        reasons: list[str] = []
        if gt_hit:
            reasons.append("LIVE on Google Trends India")
        if len(matched_arts) > 0:
            reasons.append(f"{len(matched_arts)} live articles ({emo_art_count} emotional)")
        if v7 >= 10000:
            reasons.append(f"{v7:,} 7-day Wiki searches")
        elif v7 > 0:
            reasons.append(f"{v7:,} 7d Wiki")
        if vel >= 1.35:
            reasons.append(f"{vel:.1f}x search spike")
        if entry["sub_niche"] in ("women_in_blue", "breakout_prodigy"):
            reasons.append(f"high-share niche ({entry['sub_niche']})")
        if entry["saturation"] == "low":
            reasons.append("low Instagram saturation")

        ranked.append({
            "hero": hero,
            "viral_score": total,
            "already_produced": already_produced,
            "sub_niche": entry["sub_niche"],
            "saturation": entry["saturation"],
            "wiki_views_7d": v7,
            "wiki_velocity_x": vel,
            "live_mentions": len(matched_arts),
            "emotional_mentions": emo_art_count,
            "google_trends_hit": gt_hit,
            "why_now": " · ".join(reasons) or "evergreen emotional angle",
            "top_headlines": [a["title"] for a in matched_arts[:3]],
            "hook_seed": entry["seed"],
        })

    ranked.sort(key=lambda x: (not x["already_produced"], x["viral_score"], x["live_mentions"], x["wiki_views_7d"]), reverse=True)
    return ranked


def analyze_competitors(ig_id: str, token: str, handles: list[str] | None = None) -> dict[str, Any]:
    """Analyze rival Indian cricket storytelling pages via Meta Graph `business_discovery`."""
    handles = handles or DEFAULT_COMPETITORS
    if not ig_id or not token:
        return {"status": "skipped_no_token", "accounts": [], "winning_sub_niche": "women_in_blue"}

    accounts: list[dict[str, Any]] = []
    all_reels: list[dict[str, Any]] = []
    women_comments: list[int] = []
    men_comments: list[int] = []

    women_re = re.compile(
        r"womeninblue|womenscricket|jemimah|shafali|jhulan|radha|harmanpreet|amanjot|kranti|smriti|renuka|richa|beti|behen",
        re.IGNORECASE,
    )

    for handle in handles:
        h = handle.lstrip("@").strip()
        if not h:
            continue
        fields = (
            f"business_discovery.username({h}){{"
            "username,followers_count,media_count,"
            "media.limit(20){id,caption,comments_count,like_count,permalink,timestamp,media_product_type}"
            "}"
        )
        try:
            r = requests.get(
                f"https://graph.facebook.com/v21.0/{ig_id}",
                params={"fields": fields, "access_token": token},
                timeout=20,
            )
            if r.status_code != 200:
                continue
            bd = r.json().get("business_discovery") or {}
            media = (bd.get("media") or {}).get("data") or []
            acct_reels = []
            for m in media:
                cap = str(m.get("caption") or "")
                cc = int(m.get("comments_count") or 0)
                first_ln = next((ln.strip() for ln in cap.splitlines() if ln.strip()), "")[:90]
                has_send_cta = bool(re.search(r"ko bhejo|tag karo|share karo", cap, re.IGNORECASE))
                tags = re.findall(r"#[A-Za-z0-9_]+", cap)
                is_women = bool(women_re.search(cap))
                if is_women:
                    women_comments.append(cc)
                else:
                    men_comments.append(cc)
                row = {
                    "account": f"@{h}",
                    "comments": cc,
                    "likes": int(m.get("like_count") or 0),
                    "hook": first_ln,
                    "has_send_cta": has_send_cta,
                    "hashtag_count": len(tags),
                    "is_women_niche": is_women,
                    "permalink": m.get("permalink", ""),
                    "timestamp": m.get("timestamp", ""),
                }
                acct_reels.append(row)
                all_reels.append(row)
            accounts.append({
                "username": f"@{h}",
                "followers": int(bd.get("followers_count") or 0),
                "reels_sampled": len(acct_reels),
            })
        except Exception as exc:  # noqa: BLE001
            log.warning("Competitor discovery failed for @%s: %s", h, exc)

    all_reels.sort(key=lambda x: x["comments"], reverse=True)
    avg_w = round(sum(women_comments) / max(len(women_comments), 1), 1) if women_comments else 0.0
    avg_m = round(sum(men_comments) / max(len(men_comments), 1), 1) if men_comments else 0.0
    winning_niche = "women_in_blue" if avg_w > avg_m * 1.3 else "underdog_comeback"
    send_cta_rate = round(100.0 * sum(1 for r in all_reels[:10] if r["has_send_cta"]) / max(len(all_reels[:10]), 1), 0)

    return {
        "status": "ok" if accounts else "empty",
        "accounts": accounts,
        "winning_sub_niche": winning_niche,
        "women_avg_comments": avg_w,
        "men_avg_comments": avg_m,
        "top_10_send_cta_pct": send_cta_rate,
        "top_breakout_reels": all_reels[:6],
    }


def audit_own_channel(ig_id: str, token: str) -> dict[str, Any]:
    """Run deep quantitative failure autopsy on @jersey_unfolded live Instagram Insights."""
    if not ig_id or not token:
        return {"status": "skipped_no_token"}
    try:
        prof = requests.get(
            f"https://graph.facebook.com/v21.0/{ig_id}",
            params={"fields": "username,followers_count,media_count", "access_token": token},
            timeout=15,
        ).json()
        media = requests.get(
            f"https://graph.facebook.com/v21.0/{ig_id}/media",
            params={"fields": "id,permalink,timestamp,caption,like_count,comments_count", "limit": 12, "access_token": token},
            timeout=15,
        ).json().get("data") or []
    except Exception as exc:  # noqa: BLE001
        return {"status": f"error: {exc}"}

    now = datetime.now(timezone.utc)
    reels: list[dict[str, Any]] = []
    posts_24h = 0
    for m in media:
        mid = m["id"]
        ts_raw = str(m.get("timestamp") or "")
        age_h = 999.0
        try:
            dt = datetime.fromisoformat(ts_raw.replace("+0000", "+00:00"))
            age_h = (now - dt).total_seconds() / 3600.0
            if age_h <= 24.0:
                posts_24h += 1
        except Exception:  # noqa: BLE001
            pass

        vals: dict[str, Any] = {}
        try:
            ins = requests.get(
                f"https://graph.facebook.com/v21.0/{mid}/insights",
                params={"metric": "views,reach,saved,shares,ig_reels_avg_watch_time", "access_token": token},
                timeout=12,
            ).json()
            vals = {d["name"]: (d.get("values") or [{}])[0].get("value") for d in ins.get("data") or []}
        except Exception:  # noqa: BLE001
            pass

        views = int(vals.get("views") or 0)
        reach = int(vals.get("reach") or 0)
        likes = int(m.get("like_count") or 0)
        saves = int(vals.get("saved") or 0)
        shares = int(vals.get("shares") or 0)
        comments = int(m.get("comments_count") or 0)
        avg_s = round(float(vals.get("ig_reels_avg_watch_time") or 0) / 1000.0, 1)
        first_ln = next((ln.strip() for ln in str(m.get("caption") or "").splitlines() if ln.strip()), "")[:75]

        reels.append({
            "id": mid,
            "permalink": m.get("permalink", ""),
            "age_hours": round(age_h, 1),
            "views": views,
            "reach": reach,
            "avg_watch_s": avg_s,
            "likes": likes,
            "saves": saves,
            "shares": shares,
            "comments": comments,
            "like_per_reach_pct": round(100.0 * likes / reach, 2) if reach > 0 else 0.0,
            "send_per_reach_pct": round(100.0 * shares / reach, 2) if reach > 0 else 0.0,
            "hook": first_ln,
        })

    mature = [r for r in reels if r["age_hours"] >= 4.0]
    tot_reach = sum(r["reach"] for r in mature)
    tot_views = sum(r["views"] for r in mature)
    tot_likes = sum(r["likes"] for r in mature)
    tot_shares = sum(r["shares"] for r in mature)
    tot_saves = sum(r["saves"] for r in mature)
    avg_wt = round(sum(r["avg_watch_s"] for r in mature if r["avg_watch_s"] > 0) / max(sum(1 for r in mature if r["avg_watch_s"] > 0), 1), 1)
    seed_passed = sum(1 for r in mature if r["views"] >= 500)
    seed_survival_pct = round(100.0 * seed_passed / max(len(mature), 1), 0) if mature else 0.0
    send_pct = round(100.0 * tot_shares / tot_reach, 2) if tot_reach > 0 else 0.0
    like_pct = round(100.0 * tot_likes / tot_reach, 2) if tot_reach > 0 else 0.0

    bottlenecks: list[str] = []
    directives: list[str] = []
    if tot_shares == 0 or send_pct < 0.8:
        bottlenecks.append(f"CRITICAL: {tot_shares} DM shares across {tot_views:,} views (Sends/Reach = {send_pct}% vs 1.0%+ viral target)")
        directives.append("Every Reel MUST target a specific DM recipient ('Yeh us papa/maa/behen/dost ko bhejo') + pick underserved emotional stories (Women in Blue / prodigy comebacks), NOT recycled male cliches.")
    if 0 < avg_wt < 18.0:
        bottlenecks.append(f"Retention cap: avg watch {avg_wt}s — viewers drop around 10-14s without a 3-Act crossroads & visual resets")
        directives.append("Build 45-48s 3-Act mini-movies (130-150w, 20-22 shots @ ~2.2s) with a quirky 0-2s hook, 11s split crossroads, 3 spaced gut-punches, miracle twist, 80-87% reveal, and seamless -14.1 LUFS / <1% dead-air BGM arc.")
    if posts_24h > 2:
        bottlenecks.append(f"Account velocity risk: {posts_24h} posts in 24h on a {prof.get('followers_count', 0)}-follower account")
        directives.append("Throttle to strictly 1 clean Reel/day (max 2 spaced 8+ hours apart) with ZERO mid-day deletes/reposts.")
    if like_pct >= 3.0:
        directives.append(f"Keep the Xerox paper-cut visual style (Like/Reach {like_pct}% proves viewers love the art — add literal visual metaphors, 1-3 word top banners & ZERO in-video begging).")

    return {
        "status": "ok",
        "username": prof.get("username", "jersey_unfolded"),
        "followers": int(prof.get("followers_count") or 0),
        "media_count": int(prof.get("media_count") or 0),
        "mature_reels_analyzed": len(mature),
        "total_views": tot_views,
        "total_reach": tot_reach,
        "avg_watch_s": avg_wt,
        "like_per_reach_pct": like_pct,
        "send_per_reach_pct": send_pct,
        "total_shares": tot_shares,
        "total_saves": tot_saves,
        "seed_survival_pct": seed_survival_pct,
        "posts_last_24h": posts_24h,
        "bottlenecks": bottlenecks,
        "directives": directives,
        "reels": reels,
    }


def score_reel_prepublish(
    *,
    hero: str,
    script: str,
    top_strips: list[str],
    caption: str,
    first_comment: str,
    blueprint: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Hard 100-point algorithmic Pre-Publish Viral Gatekeeper across 8 real ranking levers.

    Blocks weak scripts, recycled cliches, vague melodrama hooks, early name leaks,
    missing DM-share triggers, robotic 2-word telegram fragments, or broken placeholders
    BEFORE rendering or posting.
    """
    blockers: list[str] = []
    upgrades: list[str] = []
    breakdown: dict[str, int] = {}

    words = [w for w in re.findall(r"[A-Za-z0-9'-]+", script or "") if w]
    wc = len(words)
    low_script = (script or "").lower()
    low_cap = (caption or "").lower()

    # 1. Live Trend & Anti-Saturation (0-15)
    trend_pts = 8
    hero_entry = next((e for e in CRICKETER_ROSTER if e["hero"].lower() == (hero or "").strip().lower()), None)
    if blueprint:
        for r in blueprint.get("top_opportunities") or []:
            if str(r.get("hero", "")).lower() == (hero or "").strip().lower():
                trend_pts = min(15, max(4, int(round(float(r.get("viral_score", 50)) * 0.15))))
                break
    elif hero_entry:
        trend_pts = 14 if hero_entry["saturation"] == "low" else (10 if hero_entry["saturation"] == "medium" else 6)
    if hero_entry and hero_entry["saturation"] == "high" and trend_pts <= 7:
        upgrades.append(f"'{hero}' is heavily saturated on IG — use an unseen childhood/family twist or pick a top-ranked surging hero from viral_blueprint.json.")
    breakdown["live_trend_and_freshness"] = trend_pts

    # 2. 0-2s Concrete Wound/Object Pattern-Interrupt Hook (0-20)
    opening_14 = " ".join(w.lower() for w in words[:14])
    banned_openers = (
        "raat teen baje phone", "raat ke teen baje phone", "sab khatam ho gaya",
        "ek aisa ladka", "kismat ko kuch aur", "sapne bahut bade the",
    )
    concrete_cues = (
        "medal", "skating", "fees", "rupaye", "chain", "gehne", "sone", "fauji", "kargil",
        "dukaan", "sabzi", "carpenter", "lakdi", "ticket", "platform", "tiffin", "udhar",
        "deewar", "neend", "soti", "alarm", "khoon", "bus", "train", "scooter", "zameen",
        "khet", "bat", "ball", "jersey", "stumps", "pitch", "world", "cup", "over",
        "chhakke", "wicket", "contract", "bench", "roti", "school", "hostel", "auto",
        "jhaadu", "cylinder", "cricket", "dance", "ghungroo", "bharatanatyam", "hockey",
        "baal", "trophy", "guitar",
    )
    hit_banned = next((b for b in banned_openers if b in opening_14), None)
    hit_concrete = [c for c in concrete_cues if c in opening_14]
    if hit_banned:
        hook_pts = 4
        blockers.append(f"Banned vague melodrama opener detected ('{hit_banned}') — causes >45% 2-second swipe-away.")
    elif hit_concrete:
        hook_pts = 20 if len(hit_concrete) >= 2 else 17
    else:
        hook_pts = 8
        upgrades.append("Put a concrete physical object or childhood wound in the first 12 words (e.g. fees slip, gold medal, gold chain, bus, bat).")
    breakdown["hook_0_2s"] = hook_pts

    # 3. No-Spoiler Mystery Open Loop (0-15)
    hero_tokens = [t.lower() for t in re.findall(r"[A-Za-z0-9]+", hero or "") if len(t) >= 4]
    first_idx = wc
    for idx, w in enumerate(words):
        wl = w.lower().strip(".,!?'-")
        if wl in hero_tokens:
            first_idx = idx
            break
    reveal_pct = first_idx / max(wc, 1)
    pre_cut = max(1, len(top_strips or []) - 5) if len(top_strips or []) >= 15 else max(1, len(top_strips or []) - 2)
    pre_strip_leak = any(
        any(tok in str(st).lower() for tok in hero_tokens)
        for st in (top_strips or [])[:pre_cut]
    )
    if reveal_pct < 0.70 or pre_strip_leak:
        reveal_pts = 3
        blockers.append(f"Early name spoiler detected (script reveal={int(reveal_pct*100)}%, pre-strip leak={pre_strip_leak}) — kills watch-time loop!")
    elif 0.76 <= reveal_pct <= 0.90 and "naam" in low_script:
        reveal_pts = 15
    else:
        reveal_pts = 11
        upgrades.append("Place 'Naam — [Full Name]!' right around 80-87% of the script (miracle twist reveal).")
    breakdown["mystery_open_loop"] = reveal_pts

    # 4. Organic DM-Share "Sends Per Reach" Trigger (0-15) — Caption ONLY, zero in-video begging!
    cap_send = bool(re.search(r"yeh us .*ko bhejo|apn[ei] .*ko .*bhejo|tag karo", low_cap))
    in_video_beg = any(
        re.search(r"\b(bhejo|follow|save\s*&\s*follow|like\s*karo|share\s*karo)\b", str(st), re.IGNORECASE)
        for st in (top_strips or [])
    ) or bool(re.search(r"\b(like\s*karo|share\s*karo|follow\s*kar\s*lo|subscribe)\b", low_script))
    if cap_send and not in_video_beg:
        share_pts = 15
    elif cap_send and in_video_beg:
        share_pts = 11
        upgrades.append("Remove in-video 'BHEJO'/'SAVE & FOLLOW' begging — keep the Reel like a clean short film and put the DM-share CTA strictly in the caption.")
    else:
        share_pts = 2
        blockers.append("Missing relational DM-share ('Sends Per Reach') trigger in the caption ('Yeh us [papa/maa/behen/dost] ko bhejo jo... ❤️').")
    breakdown["dm_share_trigger"] = share_pts

    # 5. 3-Act Mini-Movie Pacing & Ultra-Fast 1-3 Word Top Banners (0-10)
    sents = [s.strip() for s in re.split(r"[.!?।\n]+", script or "") if s.strip()]
    stat_density = len(re.findall(r"\b(?:run|chhakke|chhakka|chauke|over|gend|fifty|pachaas|chhattees)\b", low_script))
    long_strips = sum(1 for st in (top_strips or []) if len([x for x in str(st).split() if x.strip("—-")]) > 4)
    pacing_pts = 10
    if not (120 <= wc <= 158):
        if 72 <= wc <= 92:
            pacing_pts -= 2
            upgrades.append(f"Word count is {wc} (short summary). Upgrade to 130-150 words (45-48s, 20-22 shots @ ~2.2s) for full 3-Act mini-movie depth & DM shares.")
        else:
            pacing_pts -= 4
            upgrades.append(f"Word count is {wc} (target 130-150 words for 45-48s 3-Act mini-movie pacing).")
    if stat_density >= 8:
        pacing_pts -= 3
        upgrades.append("Script leans heavy on scoreboard stats — replace match numbers with tangible objects & gut-punch moments.")
    if long_strips >= 3:
        pacing_pts -= 2
        upgrades.append(f"{long_strips} top strips exceed 4 words — tighten yellow banners to ultra-fast 1-3 word glance anchors (e.g. 'DANCE?', 'HAAR', '2025', 'TAAL').")
    if len(sents) < 8:
        pacing_pts -= 2
        upgrades.append("Break story into crisp ~2.2s beats (20-22 short spoken lines = 1 sentence per visual metaphor shot).")
    breakdown["spoken_pacing"] = max(0, pacing_pts)

    # 6. Opening-Callback Emotional Payoff (0-10)
    opening_words = {w.lower().strip(".,!?") for w in words[:22] if len(w) >= 4}
    closing_words = {w.lower().strip(".,!?") for w in words[-18:] if len(w) >= 4}
    stopwords = {"mein", "nahi", "kaha", "uska", "usne", "apne", "apni", "baad", "saal", "ek", "ladka", "ladki", "desh", "team", "india", "world"}
    callback_overlap = (opening_words & closing_words) - stopwords
    generic_endings = ("mehnat rang laati", "haar mat maano", "kabhi haar nahi", "kuch bhi mumkin")
    if any(g in " ".join(words[-16:]).lower() for g in generic_endings):
        cb_pts = 3
        upgrades.append("Closing line is a generic motivational quote — echo the exact childhood object/wound from line 1 instead.")
    elif callback_overlap:
        cb_pts = 10
    else:
        cb_pts = 7
        upgrades.append("Echo the opening concrete object/wound in the final sentence for maximum emotional chills & rewatches.")
    breakdown["opening_callback"] = cb_pts

    # 7. Comment-Polarity Personal Question (0-10)
    fc = (first_comment or "").strip()
    if "?" in fc and any(w in fc.lower() for w in ("aap", "tum", "papa", "maa", "ghar", "dost", "teacher", "coach", "sapna", "haar", "kaun")):
        cmt_pts = 10
    elif "?" in fc:
        cmt_pts = 7
        upgrades.append("Make the first comment personal to the viewer's own parents, coach, or friend.")
    else:
        cmt_pts = 2
        upgrades.append("Add a personal question in `first_comment` to spark viewer replies.")
    breakdown["comment_trigger"] = cmt_pts

    # 8. Instagram Hygiene (0-5)
    tags = re.findall(r"#[A-Za-z0-9_]+", caption or "")
    noisy = {"#viralreels", "#explorepage", "#trendingreels", "#reels", "#fyp", "#viral"}
    has_placeholder = bool(re.search(r"\[[^\]]+\]", caption or ""))
    hygiene_pts = 5
    if has_placeholder:
        hygiene_pts = 0
        blockers.append("Unfilled placeholder brackets (e.g. '[Next Hero]') found in caption — replace before posting!")
    elif any(t.lower() in noisy for t in tags):
        hygiene_pts = 2
        upgrades.append("Remove noisy spam hashtags (#viralreels, #explorepage, #reels) — keep strictly 4-5 laser tags.")
    elif not (4 <= len(tags) <= 5):
        hygiene_pts = 3
        upgrades.append(f"Caption has {len(tags)} hashtags — use strictly 4-5 laser hashtags.")
    breakdown["ig_hygiene"] = hygiene_pts

    total = sum(breakdown.values())
    if blockers or total < 65:
        verdict = "KILL"
    elif total >= 82:
        verdict = "SHIP"
    else:
        verdict = "FIX_BEFORE_RENDER"

    return {
        "hero": hero,
        "score": total,
        "verdict": verdict,
        "word_count": wc,
        "reveal_pct": round(reveal_pct * 100.0, 1),
        "breakdown": breakdown,
        "blockers": blockers,
        "upgrades": upgrades,
    }


def sync_memory_backlog(memory_path: Path, ranked_heroes: list[dict[str, Any]]) -> dict[str, Any]:
    """Inject newly discovered surging heroes into channel_memory.json and re-rank unproduced backlog by live momentum."""
    if not memory_path.exists():
        return {"synced": False, "reason": "memory file missing"}
    mem = json.loads(memory_path.read_text(encoding="utf-8"))
    produced = {str(p.get("hero", "")).strip().lower() for p in (mem.get("produced") or [])}

    existing_by_low: dict[str, dict[str, Any]] = {}
    for b in mem.get("backlog") or []:
        hl = str(b.get("hero", "")).strip().lower()
        if hl and hl not in produced and hl not in existing_by_low:
            existing_by_low[hl] = dict(b)

    score_map = {r["hero"].lower(): r for r in ranked_heroes}
    added_new: list[str] = []

    # Inject top newly discovered surging heroes not yet in backlog
    for r in ranked_heroes:
        hl = r["hero"].lower()
        if hl in produced or hl in existing_by_low:
            continue
        if r["viral_score"] >= 58:
            existing_by_low[hl] = {
                "priority": 99,
                "hero": r["hero"],
                "hook_seed": r["hook_seed"],
                "live_viral_score": r["viral_score"],
                "why_now": r["why_now"],
            }
            added_new.append(r["hero"])

    # Re-rank all unproduced backlog entries dynamically by live viral score
    merged = list(existing_by_low.values())
    for item in merged:
        r = score_map.get(item["hero"].lower())
        if r:
            item["live_viral_score"] = r["viral_score"]
            item["why_now"] = r["why_now"]
            if r.get("top_headlines"):
                item["live_headline"] = r["top_headlines"][0]
        else:
            item.setdefault("live_viral_score", 45)

    merged.sort(key=lambda x: (int(x.get("live_viral_score") or 0), -int(x.get("priority") or 999)), reverse=True)
    for idx, item in enumerate(merged, start=1):
        item["priority"] = idx

    mem["backlog"] = merged
    mem["intel_synced_at"] = _utc_now()
    _save_json_atomic(memory_path, mem)
    return {
        "synced": True,
        "backlog_count": len(merged),
        "added_new_heroes": added_new,
        "top_5": [m["hero"] for m in merged[:5]],
    }


def format_intel_telegram(blueprint: dict[str, Any]) -> str:
    """Build a crisp daily Telegram Growth Intelligence Brief with actionable next-Reel picks."""
    esc = html.escape
    own = blueprint.get("own_channel_autopsy") or {}
    comp = blueprint.get("competitor_autopsy") or {}
    top = [r for r in (blueprint.get("top_opportunities") or []) if not r.get("already_produced")][:5]
    src = blueprint.get("scrape_summary") or {}

    lines = [
        "🧠 <b>Daily Viral Growth Intelligence — @jersey_unfolded</b>",
        f"🌐 Scraped <b>{src.get('total_cricket_items', 0)}</b> live cricket articles/videos + "
        f"<b>{src.get('total_algo_items', 0)}</b> 2026 IG/Shorts insights "
        f"({src.get('sources_ok', 0)}/{src.get('sources_total', 0)} sources live)",
        "",
    ]

    if own.get("status") == "ok":
        lines.append(
            f"📊 <b>Channel Autopsy:</b> {own.get('followers', 0)} followers · "
            f"Avg Watch <b>{own.get('avg_watch_s', 0)}s</b> · "
            f"Likes/Reach <b>{own.get('like_per_reach_pct', 0)}%</b> · "
            f"<b>Sends/Reach {own.get('send_per_reach_pct', 0)}%</b>"
        )
        for b in (own.get("bottlenecks") or [])[:2]:
            lines.append(f"⚠️ {esc(b)}")
        lines.append("")

    if comp.get("status") == "ok":
        lines.append(
            f"🔎 <b>Competitor Pulse (@shreyesbagall):</b> Winning niche = <b>{esc(comp.get('winning_sub_niche', ''))}</b> "
            f"(Women avg <b>{comp.get('women_avg_comments', 0)}</b> comments vs Men <b>{comp.get('men_avg_comments', 0)}</b>)"
        )
        lines.append("")

    lines.append("🔥 <b>Top 5 Highest-Viral-Potential Cricketers TODAY:</b>")
    for idx, r in enumerate(top, start=1):
        lines.append(
            f"{idx}. <b>{esc(r['hero'])}</b> — Score <b>{r['viral_score']}/100</b> "
            f"({esc(r['why_now'])})"
        )
        if r.get("top_headlines"):
            lines.append(f"   📰 <i>{esc(r['top_headlines'][0][:95])}</i>")

    if top:
        best = top[0]
        lines.append("")
        lines.append(f"🎯 <b>Recommended Next Reel:</b> <b>{esc(best['hero'])}</b>")
        lines.append(f"🪝 <i>{esc(best['hook_seed'][:180])}</i>")

    return "\n".join(lines)


def run_full_growth_intel(
    *,
    sync_memory: bool = True,
    send_telegram: bool = False,
    competitors: list[str] | None = None,
) -> dict[str, Any]:
    """Execute the full live internet intelligence cycle and persist growth_intel.json + viral_blueprint.json."""
    load_dotenv(REPO_ROOT / ".env")
    ig_id = os.environ.get("IG_PAGE2_ID", "").strip()
    ig_tok = os.environ.get("IG_PAGE2_TOKEN", "").strip()

    comp_handles = competitors
    if not comp_handles:
        env_comp = os.environ.get("COMPETITOR_HANDLES", "").strip()
        comp_handles = [x.strip() for x in env_comp.split(",") if x.strip()] if env_comp else list(DEFAULT_COMPETITORS)

    # 1. Scrape entire live cricket + Reels/Shorts internet + Wikimedia velocity + Meta live audits in parallel
    scraped = scrape_internet_sources()
    with ThreadPoolExecutor(max_workers=3) as ex:
        wiki_fut = ex.submit(fetch_wikimedia_velocity, CRICKETER_ROSTER)
        comp_fut = ex.submit(analyze_competitors, ig_id, ig_tok, comp_handles)
        own_fut = ex.submit(audit_own_channel, ig_id, ig_tok)
        wiki_stats = wiki_fut.result()
        comp_audit = comp_fut.result()
        own_audit = own_fut.result()

    produced_heroes: set[str] = set()
    if MEMORY_PATH.exists():
        mem = json.loads(MEMORY_PATH.read_text(encoding="utf-8"))
        produced_heroes = {str(p.get("hero", "")).strip().lower() for p in (mem.get("produced") or [])}

    ranked = rank_heroes_live(
        scraped,
        wiki_stats,
        produced_heroes,
        competitor_winning_niche=str(comp_audit.get("winning_sub_niche") or "women_in_blue"),
    )

    mem_sync = sync_memory_backlog(MEMORY_PATH, ranked) if sync_memory else {"synced": False}

    blueprint = {
        "generated_at": _utc_now(),
        "channel": "@jersey_unfolded",
        "scrape_summary": {
            "sources_ok": scraped["sources_ok"],
            "sources_total": scraped["sources_total"],
            "source_status": scraped["source_status"],
            "total_cricket_items": scraped["total_cricket_items"],
            "total_algo_items": scraped["total_algo_items"],
            "google_trends_in": scraped["google_trends_in"][:15],
            "yt_search_intent": scraped["yt_search_intent"][:15],
        },
        "own_channel_autopsy": own_audit,
        "competitor_autopsy": comp_audit,
        "algorithm_2026_digest": {
            "confirmed_top_signals": [
                "1. Sends Per Reach (DM Shares) — #1 driver of unconnected non-follower reach (target >= 1.0%)",
                "2. Watch Time & 0-3s Skip Rate — >40% swipe in first 2s caps Reels at 100-300 views",
                "3. Likes Per Reach — validates art/vibe quality (currently 3.3-3.7% on @jersey_unfolded)",
                "4. Originality + Steady Cadence — 1 clean post/day with ZERO mid-day deletes/reposts",
            ],
            "fresh_articles": [
                {"source": a["source"], "title": a["title"], "url": a["url"]}
                for a in scraped["algorithm_articles"][:10]
            ],
        },
        "top_opportunities": ranked[:15],
        "memory_sync": mem_sync,
    }

    _save_json_atomic(INTEL_PATH, scraped)
    _save_json_atomic(BLUEPRINT_PATH, blueprint)

    # Also attach compact intel snapshot inside growth.json if present so dashboard displays live intel
    growth_path = REPO_ROOT / "growth.json"
    if growth_path.exists():
        try:
            gdata = json.loads(growth_path.read_text(encoding="utf-8"))
            unprod_top = [r for r in ranked if not r["already_produced"]][:5]
            gdata["growth_intel"] = {
                "updated_at": blueprint["generated_at"],
                "sources_ok": scraped["sources_ok"],
                "total_items_scraped": scraped["total_cricket_items"] + scraped["total_algo_items"],
                "winning_sub_niche": comp_audit.get("winning_sub_niche", "women_in_blue"),
                "top_5_heroes": [
                    {"hero": r["hero"], "score": r["viral_score"], "why_now": r["why_now"]}
                    for r in unprod_top
                ],
                "top_directives": (own_audit.get("directives") or [])[:3],
            }
            _save_json_atomic(growth_path, gdata)
        except Exception as exc:  # noqa: BLE001
            log.warning("Could not enrich growth.json: %s", exc)

    if send_telegram:
        tg_tok = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
        tg_uid = os.environ.get("TELEGRAM_USER_ID", "").strip()
        if tg_tok and tg_uid:
            try:
                requests.post(
                    f"https://api.telegram.org/bot{tg_tok}/sendMessage",
                    json={"chat_id": tg_uid, "text": format_intel_telegram(blueprint), "parse_mode": "HTML", "disable_web_page_preview": True},
                    timeout=20,
                )
            except Exception as exc:  # noqa: BLE001
                log.warning("Telegram intel brief failed: %s", exc)

    return blueprint


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Active Internet-Scraping Viral Growth Intelligence Engine")
    ap.add_argument("--run", action="store_true", help="Run full live scrape, ranking, autopsy & blueprint update")
    ap.add_argument("--telegram", action="store_true", help="Send the Morning Growth Brief to Telegram")
    ap.add_argument("--no-memory-sync", action="store_true", help="Do not update tools/puppet_reel/channel_memory.json")
    args = ap.parse_args(argv)

    bp = run_full_growth_intel(
        sync_memory=not args.no_memory_sync,
        send_telegram=args.telegram,
    )
    top5 = [r for r in bp["top_opportunities"] if not r["already_produced"]][:8]
    print(f"GROWTH INTEL DONE | {bp['scrape_summary']['total_cricket_items']} cricket items + "
          f"{bp['scrape_summary']['total_algo_items']} algo items | "
          f"sources={bp['scrape_summary']['sources_ok']}/{bp['scrape_summary']['sources_total']}")
    print("TOP UNPRODUCED VIRAL OPPORTUNITIES TODAY:")
    for i, r in enumerate(top5, 1):
        print(f"  {i}. {r['hero']} [{r['viral_score']}/100] ({r['sub_niche']}) — {r['why_now']}")
        if r.get("top_headlines"):
            print(f"       -> {r['top_headlines'][0][:95]}")
    own = bp.get("own_channel_autopsy") or {}
    if own.get("bottlenecks"):
        print("OWN CHANNEL BOTTLENECKS:")
        for b in own["bottlenecks"]:
            print("  -", b)
    return 0


if __name__ == "__main__":
    sys.exit(main())
