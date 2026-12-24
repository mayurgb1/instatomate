"""Workflow "trends": Hyper-Scale AI & Live-Web Viral Trend Radar (v3).

Multi-engine viral discovery & ranking pipeline:
  1. Live Internet Scraper: scrapes trending YouTube Shorts ("This Week" / "This Month")
     across viral animation/horror/stickman/3D-POV queries + extracts creators' linked
     Instagram handles directly from channel pages, verified via official Graph API.
  2. Multi-Bucket AI Scout + @Mention Graph Snowball: continuously discovers fresh
     high-velocity Instagram Reels creators beyond initial seed handles.
  3. Parallel Graph Scanner: scans 75+ creators concurrently in ~12s, prioritizing
     active (<14d) viral leaders + fresh internet discoveries over dormant seeds.
  4. Strict Freshness & True Breakout Math: hard age cutoff (default 14 days — ZERO
     year-old fallbacks), minimum engagement floor, sub-linear follower scaling, and
     raw-engagement breakout ratio (eliminates fake "700x" boosts on low-like flops).
  5. High-Intelligence AI Viral Judge (Gemini 3 Flash / Gemini 4 Helium cascade, 8192 tokens):
     filters out corporate trailers, off-niche fluff, and promos; re-ranks by scroll-stopping
     hook strength + real engagement velocity; generates 25 tiered trending hashtags.

Analysis only: never downloads or reposts other creators' videos.

Usage: python -m src.trends
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import logging
import os
import re
import statistics
import sys
import time
import urllib.parse
from collections import Counter
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .config import Config, load_config
from .log import setup_logging
from .telegram import TelegramClient, esc

log = logging.getLogger("trends")
HASHTAG_RE = re.compile(r"#(\w+)", re.UNICODE)
MENTION_RE = re.compile(r"(?<![\w.])@([A-Za-z0-9._]{2,30})")
TRENDS_FILE = "trends.json"

DEFAULT_AI_MODELS = [
    "gemini-3-flash-preview",
    "gemini-3.1-flash-lite-preview",
    "gemini-3.5-flash-lite",
    "gemini-3.5-flash",
    "gemini-4-helium",
]

# Pure junk/bot/promo/gaming-meme tags to exclude from hashtag suggestions
SPAM_TAGS = {
    "follow", "followme", "followforfollow", "f4f", "like", "likeforlike", "l4l",
    "share", "comment", "claudecode", "codedshorts", "video", "videos", "insta",
    "linkinbio", "ad", "sponsored", "giveaway", "promo", "merch", "shopnow",
    "gta6", "gtavi", "minecraft", "roblox", "fortnite", "dnd", "rpg", "klingai",
}

BAD_IG_PATHS = {
    "p", "reel", "reels", "explore", "stories", "popular", "accounts", "about",
    "legal", "tv", "developer", "directory", "topics", " press", "blog", "help",
}

# Live Google Search queries (via free Serper.dev or Tavily API, Past 7 Days filter)
# Searches ALL of Instagram openly by niche — zero dependency on a fixed channel list!
GOOGLE_SEARCH_QUERIES = [
    'site:instagram.com/reel "पिशाचिनी" OR "पिशाच" कहानी 3d horror animation',
    'site:instagram.com/reel "लाश" OR "भूत" कहानी hindi animated horror story',
    'site:instagram.com/reel "bhootkikahani" OR "darawnikahani" OR "hindihorror" 3d animation',
    'site:instagram.com/reel "pisachini" OR "pishachini" OR "chudail" 3d animation story',
    'site:instagram.com/reel "indian horror" OR "hindikahani" 3d animated horror',
    'site:instagram.com/reel "what would you do" animation storytime',
    'site:instagram.com/reel "stickman" horror OR survival OR mystery',
    'site:instagram.com/reel "night shift" OR "scary rules" horror animation',
    'site:instagram.com/reel "plot twist" horror OR thriller animation "part 1"',
    'site:instagram.com/reel "3d animation" horror OR survival OR "what if"',
]
# Legacy optional YouTube Shorts queries (disabled when web_scrape: false)
WEB_DISCOVERY_QUERIES = [
    "would you press the button stickman animation",
    "10 million dollars or save stickman choice animation",
    "deadly choice stickman story what would you do",
    "stickman moral dilemma animation shorts",
    "stickman horror storytime what would you do",
    "stickman survival choice animation shorts",
    "choose a or b survival horror animation",
    "stickman rules horror animated story",
    "3d animation what if pov survival dilemma",
    "would you survive 3d animation pov",
    "night shift rules horror animated story",
    "scary animated stories plot twist shorts",
    "dark horror animation shorts viral",
    "interactive story your choice has consequences animation",
    "dystopian dark choice animation shorts",
    "last person on earth stickman story shorts",
    "uncanny analog horror animation shorts",
    "betrayal plot twist stickman animation shorts",
]

# Obvious promo / trailer / gaming-meme / IQ-brainrot / AI-tool-ad / celebrity / TV / podcast / anime keywords
JUNK_CAPTION_RE = re.compile(
    r"(official trailer|in theaters|in cinemas|tickets now|pre-?order now|"
    r"merch drop|shop link in bio|link is in my (profile|bio)|want to make videos like (these|this)|"
    r"discount code|use code|giveaway alert|"
    r"lowest to highest iq|every iq level|noob vs pro|level 1 vs level|"
    r"made using (kling|runway|sora|pika|hailuo|luma)|kling\s*\d|klingai|"
    r"\b(hindu goddess|tantric|devotional|bhajan|aarti|mantra|astrology|kundali|podcast|"
    r"theranveershowpodcast|bigg\s*boss|anupamaa|jiohotstar|colors\s*tv)\b|"
    r"#(gta6|gtavi|minecraft|roblox|fortnite|dnd|rpg|gaming|gamer|anime|animeedit|manga|otaku|amv|"
    r"theapothecarydiaries|maomao|memes|shitpost|devotional|spirituality|astrology|podcast|"
    r"bollywood|anupamaa|biggboss\w*|beerbiceps|theranveershow\w*|shehnaazgill|"
    r"travel|ootd|fashion|makeup|fitness|gym|workout|cricket|ipl|football\w*|worldcup\w*|vlog)\b)",
    re.IGNORECASE,
)

# Account-level niche gate: blocks celebrities, podcasts, TV/OTT serials, anime fanpages, news & lifestyle
NON_NICHE_HANDLE_RE = re.compile(
    r"(hotstar|colorstv|starplus|starlife|sonytv|zeetv|jiotv|netflix|primevideo|"
    r"podcast|beerbiceps|ranveershow|shehnaaz|bollywood|anupamaa|biggboss|"
    r"crunchyroll|anime|otaku|memezar|shitpost|fanpage|tv9|aajtak|ndtv|"
    r"fitness|fitwith|fashion|makeup|foodie|recipe|cricket|ipl|gaming|gamer|playz|esports)",
    re.IGNORECASE,
)

NON_NICHE_BIO_RE = re.compile(
    r"\b(actor|actress|bollywood|tollywood|kollywood|singer|rapper|musician|fashion\s*model|"
    r"beauty\s*blogger|makeup\s*artist|skincare|fitness\s*coach|personal\s*trainer|bodybuilder|"
    r"cricketer|footballer|chef|food\s*blogger|travel\s*blogger|lifestyle\s*creator|vlogger|"
    r"podcast|podcaster|talk\s*show|radio\s*show|ott\s*platform|tv\s*channel|broadcaster|"
    r"soap\s*opera|daily\s*soap|serial|news\s*channel|journalist|politician|"
    r"anime\s*(edits?|memes?|clips?|fan)|manga|otaku|amv|fan\s*page|fan\s*account|"
    r"astrologer|jyotish|pandit|devotional|bhajan|kirtan|motivational\s*speaker|life\s*coach|"
    r"gamer|gaming\s*channel|esports|minecraft|roblox|fortnite|gta\s*6|bgmi|pubg)\b",
    re.IGNORECASE,
)

OFF_NICHE_CAPTION_RE = re.compile(
    r"(#(bollywood|anupamaa|biggboss\w*|beerbiceps|theranveershow\w*|shehnaazgill|"
    r"anime|animeedit|manga|otaku|theapothecarydiaries|maomao|amv|"
    r"travel|ootd|fashion|makeup|fitness|gym|workout|cricket|ipl|football\w*|worldcup\w*|"
    r"recipe|foodie|vlog|celebrity|podcast|devotional|bhajan|astrology|kundali|"
    r"gta6|gtavi|minecraft|roblox|fortnite|gaming|gamer|memes|shitpost)\b|"
    r"\b(theranveershowpodcast|bigg\s*boss|anupamaa|jiohotstar|colors\s*tv|"
    r"hindu\s*goddess|tantric|devotional|astrology|kundali)\b)",
    re.IGNORECASE,
)

# Positive proof that a discovered account creates animation / horror / story / dilemma / 3D POV reels
NICHE_ACCOUNT_PROOF_RE = re.compile(
    r"(\b(animat\w*|3d|2d|stickman|stick\s*figure|cartoon|toons?|storytime|storyteller|stories|story|"
    r"horror|scary|creepy|thriller|mystery|suspense|supernatural|folklore|haunted|ghost|"
    r"survival|what\s*would\s*you\s*do|what\s*if|dilemma|plot\s*twist|night\s*shift|scary\s*rules|"
    r"urban\s*legend|creepypasta|dark\s*tales|analog\s*horror|explainer|simulation|"
    r"pisachini|pishachini|chudail|daayan|bhoot\w*|kahani|katha|darawni\w*)\b|"
    r"(कहानी|कथा|पिशाच|भूत|चुड़ैल|डरावनी|डरावना|हॉरर|रहस्य|भाग\s*[0-9०-९]))",
    re.IGNORECASE,
)

# Strict animation/horror/story bio requirement for mega-accounts (>1.5M followers)
MEGA_NICHE_BIO_RE = re.compile(
    r"\b(animat\w*|3d|stickman|cartoon|toons?|horror|scary|creepy|stories|storytime|storyteller|"
    r"explainer|folklore|kahani|katha)\b|(कहानी|कथा|हॉरर|डरावनी|एनिमेशन)",
    re.IGNORECASE,
)

# Multi-part series detection (English & Hindi/Devanagari)
_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
NEXT_PART_CTA_RE = re.compile(
    r"(?:(?:भाग|पार्ट|एपिसोड)\s*[:#\-]?\s*(\d{1,2})\s*(?:के\s*लिए|जल्द|आने\s*वाला|आ\s*रहा)|"
    r"\b(?:follow|like|comment|subscribe|stay\s*tuned|wait|check\s+(?:my\s+)?(?:bio|profile|page)|"
    r"go\s+to\s+my\s+page)\s+(?:me\s+|us\s+)?for\s+(?:part|pt\.?|ep\.?|episode)\s*[:#\-]?\s*(\d{1,2})\b|"
    r"\b(?:part|pt\.?|ep\.?|episode)\s*[:#\-]?\s*(\d{1,2})\s+(?:coming\s*soon|out\s*soon|drops?\s*tomorrow|on\s+my\s+page|in\s+bio|pinned)\b)",
    re.IGNORECASE,
)
OWN_PART_RE = re.compile(
    r"(?:\b(?:part|pt\.?|ep\.?|episode)\s*[:#\-]?\s*(\d{1,2})(?:\s*/\s*\d{1,2})?\b|"
    r"\b(\d{1,2})(?:st|nd|rd|th)\s+part\b|"
    r"(?:भाग|पार्ट|एपिसोड)\s*[:#\-]?\s*(\d{1,2})|"
    r"#(?:part|pt|ep)(\d{1,2})\b)",
    re.IGNORECASE,
)
FINALE_PART_RE = re.compile(
    r"(?:\b(?:final\s*part|last\s*part|finale)\b|(?:अंतिम|आखिरी)\s*(?:भाग|पार्ट))",
    re.IGNORECASE,
)
_SERIES_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "you", "your", "are", "was", "were",
    "have", "has", "not", "but", "what", "when", "why", "how", "who", "part", "story", "stories",
    "animation", "animated", "horror", "scary", "reel", "reels", "viral", "follow", "comment",
}


# ------------------------------------------------------------------ pure logic
def extract_hashtags(caption: str | None) -> list[str]:
    return [h.lower() for h in HASHTAG_RE.findall(caption or "")
            if not h.isdigit() and len(h) > 1 and h.lower() not in SPAM_TAGS]


def extract_mentions(caption: str | None) -> list[str]:
    return [m.lower().rstrip(".") for m in MENTION_RE.findall(caption or "")]


def parse_ts(ts: str) -> datetime:
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%S%z")


def is_reel(m: dict) -> bool:
    return m.get("media_product_type") == "REELS" or m.get("media_type") == "VIDEO"


def debate_rate(m: dict) -> float:
    """Comments per 100 likes – high debate rate signals A/B & controversy winners."""
    likes = max(m.get("like_count") or 0, 1)
    comments = m.get("comments_count") or 0
    return round((comments / likes) * 100.0, 2)


def effective_likes(m: dict) -> int:
    """Return like_count, or estimate from comments when a creator hides likes (`like_count=None`).
    Viral Hindi/global story pages frequently hide likes on Reels getting 100-1,500+ comments."""
    lc = m.get("like_count")
    if lc is not None:
        return int(lc)
    cmts = int(m.get("comments_count") or 0)
    return cmts * 75 if cmts >= 25 else 0


def raw_engagement(m: dict) -> float:
    return float(effective_likes(m) + 5 * (m.get("comments_count") or 0))


def age_hours(m: dict, now: datetime) -> float | None:
    try:
        return max((now - parse_ts(m["timestamp"])).total_seconds() / 3600.0, 0.0)
    except (KeyError, ValueError, TypeError):
        return None


def is_niche_account(username: str, bd: dict, media: list[dict], *, is_curated: bool = False) -> tuple[bool, str]:
    """Gate discovered accounts BEFORE their reels can enter Trend Radar.

    Curated seed accounts from config.yaml pass automatically (still vetted per-reel by quality floor & AI Judge).
    Every discovered account must have zero celebrity/TV/podcast/anime/lifestyle red flags AND
    prove via bio/name/captions that it actually creates animated/horror/story/dilemma/3D content.
    """
    if is_curated:
        return True, "curated"
    u = username.lower().lstrip("@")
    name = (bd.get("name") or "").strip()
    bio = (bd.get("biography") or "").strip()
    followers = int(bd.get("followers_count") or 0)
    header_txt = f"{u} {name} {bio}"

    if NON_NICHE_HANDLE_RE.search(u):
        return False, "off-niche handle"
    if (name or bio) and NON_NICHE_BIO_RE.search(f"{name} {bio}"):
        return False, "off-niche bio"
    if followers > 1_500_000 and not MEGA_NICHE_BIO_RE.search(f"{name} {bio}"):
        return False, "mega non-niche account"

    reel_caps = [(m.get("caption") or "") for m in media if is_reel(m)]
    if reel_caps:
        off_hits = sum(1 for c in reel_caps if OFF_NICHE_CAPTION_RE.search(c))
        if off_hits >= max(2, int(len(reel_caps) * 0.35)):
            return False, "off-niche captions"

    header_proof = bool(NICHE_ACCOUNT_PROOF_RE.search(header_txt))
    cap_proofs = sum(1 for c in reel_caps if NICHE_ACCOUNT_PROOF_RE.search(c))
    if header_proof and (not reel_caps or cap_proofs >= 1):
        return True, "bio+caption niche match"
    if cap_proofs >= 2 or (reel_caps and len(reel_caps) <= 3 and cap_proofs >= 1):
        return True, "caption niche match"
    return False, "no animation/horror/story niche proof"


def extract_part_number(caption: str | None) -> int | None:
    """Extract multi-part episode number from English or Hindi/Devanagari captions.

    Recognizes explicit labels (`Part 2`, `Pt. 3`, `भाग 2`, `पार्ट 4`, `#part1`) AND
    teaser CTAs (`भाग 2 के लिए FOLLOW करो` -> Part 1, `Follow for Part 3` -> Part 2).
    Returns 99 for unnumbered finale markers (`Final Part`, `अंतिम भाग`).
    """
    if not caption:
        return None
    txt = caption.translate(_DEVANAGARI_DIGITS)
    # 1. Strip next-part CTA phrases first so "Part 2 ... Follow for Part 3" returns 2, not 3
    stripped = NEXT_PART_CTA_RE.sub(" ", txt)
    m_own = OWN_PART_RE.search(stripped)
    if m_own:
        num = int(next(g for g in m_own.groups() if g is not None))
        if 1 <= num <= 30:
            return num
    # 2. If only a next-part CTA is present (e.g. "भाग 2 के लिए FOLLOW करो"), this reel is Part (N - 1)
    m_cta = NEXT_PART_CTA_RE.search(txt)
    if m_cta:
        nxt = int(next(g for g in m_cta.groups() if g is not None))
        if 2 <= nxt <= 30:
            return nxt - 1
    # 3. Unnumbered finale marker sorts after numbered parts
    if FINALE_PART_RE.search(txt):
        return 99
    return None


def extract_series_title(caption: str | None) -> str:
    """Normalized series title from a reel's first line with part numbers/tags stripped."""
    if not caption:
        return ""
    first = caption.translate(_DEVANAGARI_DIGITS).strip().splitlines()[0]
    first = NEXT_PART_CTA_RE.sub(" ", first)
    first = OWN_PART_RE.sub(" ", first)
    first = FINALE_PART_RE.sub(" ", first)
    first = HASHTAG_RE.sub(" ", first)
    first = MENTION_RE.sub(" ", first)
    first = re.sub(r"https?://\S+", " ", first)
    first = re.sub(r"[^\w\s\u0900-\u097F]", " ", first, flags=re.UNICODE)
    return re.sub(r"\s+", " ", first).strip().lower()


def _meaningful_words(text: str) -> set[str]:
    words = re.findall(r"[\w\u0900-\u097F]{3,}", text.lower(), flags=re.UNICODE)
    return {w for w in words if w not in _SERIES_STOPWORDS and not w.isdigit()}


def annotate_series(all_items: list[dict]) -> dict[str, list[dict]]:
    """Cluster multi-part reels per creator (`@handle`) into ordered series (`Part 1 -> 2 -> 3 -> 4`).

    Handles both English titled series (`Everyone got the text except me part 1/2/3`) and
    Hindi folklore series where each part has a unique hook (`भाग 2/3/4/5 के लिए FOLLOW करो`).
    """
    by_src: dict[str, list[dict]] = {}
    for it in all_items:
        src = it.get("source") or ""
        if src.startswith("@"):
            by_src.setdefault(src, []).append(it)

    series_map: dict[str, list[dict]] = {}
    for src, reels in by_src.items():
        # Sort oldest -> newest so Part 1 -> Part 2 -> Part 3 -> Part 4 link chronologically
        ordered = sorted(reels, key=lambda x: str(x.get("timestamp") or ""))
        clusters: list[dict] = []

        for it in ordered:
            p = extract_part_number(it.get("caption"))
            if p is None:
                continue
            title = extract_series_title(it.get("caption"))
            t_words = _meaningful_words(title)
            cap_words = _meaningful_words(
                HASHTAG_RE.sub(" ", NEXT_PART_CTA_RE.sub(" ", (it.get("caption") or "").translate(_DEVANAGARI_DIGITS)))
            )
            try:
                it_ts = parse_ts(it["timestamp"]) if it.get("timestamp") else None
            except (ValueError, TypeError):
                it_ts = None

            matched = None
            # Pass 1: Strong normalized title match (handles English titled series cleanly)
            if title:
                for cl in reversed(clusters):
                    if p in cl["parts"]:
                        continue
                    ct = cl["title"]
                    if ct and len(title) >= 8 and title == ct:
                        matched = cl
                        break
                    cw = cl["title_words"]
                    if t_words and cw:
                        jacc = len(t_words & cw) / max(len(t_words | cw), 1)
                        if jacc >= 0.55:
                            matched = cl
                            break

            # Pass 2: Chronological sequential match (handles Hindi series with distinct hooks per part)
            # Scores eligible clusters so exact predecessor (Part N-1) & shared story keywords ALWAYS win
            # even when a creator interleaves another story's Part 1 between Part 3 and Part 4!
            if matched is None and p > 1:
                has_non_ascii = any(ord(ch) > 127 for ch in (it.get("caption") or ""))
                best_cl = None
                best_score = -1.0
                for cl in reversed(clusters):
                    if p in cl["parts"]:
                        continue
                    existing_nums = [n for n in cl["parts"] if n < 99]
                    max_existing = max(existing_nums) if existing_nums else 0
                    if p != 99 and p <= max_existing:
                        continue
                    delta_days = 0.0
                    if it_ts is not None and cl["last_ts"] is not None:
                        delta_days = (it_ts - cl["last_ts"]).total_seconds() / 86400.0
                        if delta_days < -0.5 or delta_days > 8.0:
                            continue
                    shared = len(cap_words & cl["cap_words"])
                    # Don't merge two unrelated long-titled English series
                    if not has_non_ascii and not cl["has_non_ascii"]:
                        if len(t_words) >= 3 and len(cl["title_words"]) >= 3 and shared == 0:
                            continue
                    # Don't jump across missing parts (e.g. Part 1 -> Part 4) unless keywords actually match
                    if p != 99 and max_existing < p - 1 and shared == 0:
                        continue
                    cand_score = (100.0 if (p != 99 and max_existing == p - 1) else 20.0) + (shared * 25.0) - (delta_days * 0.5)
                    if cand_score > best_score:
                        best_score = cand_score
                        best_cl = cl
                matched = best_cl

            if matched is None:
                matched = {
                    "title": title,
                    "title_words": set(t_words),
                    "cap_words": set(cap_words),
                    "has_non_ascii": any(ord(ch) > 127 for ch in (it.get("caption") or "")),
                    "parts": {},
                    "items": [],
                    "last_ts": it_ts,
                    "title_matches": 0,
                }
                clusters.append(matched)
            else:
                if title and title == matched["title"]:
                    matched["title_matches"] += 1
                matched["cap_words"].update(cap_words)
                if it_ts is not None and (matched["last_ts"] is None or it_ts > matched["last_ts"]):
                    matched["last_ts"] = it_ts

            matched["parts"][p] = it
            matched["items"].append((p, it))

        for cl in clusters:
            cl["items"].sort(key=lambda pair: (pair[0], str(pair[1].get("timestamp") or "")))
            first_id = str(cl["items"][0][1].get("id") or "0")
            if cl["title"] and len(cl["title"]) >= 8 and (cl["title_matches"] > 0 or not cl["has_non_ascii"]):
                skey = f"{src}::{cl['title'][:48]}"
            else:
                skey = f"{src}::s_{first_id}"
            ordered_items: list[dict] = []
            for p, it in cl["items"]:
                it["series_part"] = p
                it["series_key"] = skey
                ordered_items.append(it)
            series_map[skey] = ordered_items
    return series_map


def order_series_parts(
    top: list[dict],
    all_items: list[dict],
    seen_ids: set[str] | None = None,
    max_total: int | None = None,
    now: datetime | None = None,
) -> list[dict]:
    """Ensure multi-part stories always appear together in strict Part 1 -> 2 -> 3 -> 4 sequence.

    If Part 2/3/4 makes `top` and earlier/subsequent unseen parts exist in `all_items` from the
    same creator, pulls those unseen parts into the sequence (up to 5 consecutive parts per series)
    so you never post out of order.
    """
    if not top:
        return []
    seen = seen_ids or set()
    # Combine all_items + top (deduped by id, preferring top's AI-scored dicts)
    by_id: dict[str, dict] = {}
    for it in all_items:
        rid = it.get("id")
        if rid:
            by_id[rid] = it
    for it in top:
        rid = it.get("id")
        if rid:
            by_id[rid] = it

    series_map = annotate_series(list(by_id.values()))
    top_ids = {it.get("id") for it in top if it.get("id")}

    groups: list[tuple[float, list[dict]]] = []
    emitted_series: set[str] = set()
    emitted_ids: set[str] = set()

    for it in top:
        rid = it.get("id")
        if rid and rid in emitted_ids:
            continue
        skey = it.get("series_key")
        if skey and skey in series_map:
            if skey in emitted_series:
                continue
            emitted_series.add(skey)
            chosen: list[dict] = []
            for part_it in series_map[skey]:
                pid = part_it.get("id")
                in_top = bool(pid and pid in top_ids)
                if not in_top:
                    if pid and pid in seen:
                        continue
                    if not part_it.get("permalink") or JUNK_CAPTION_RE.search(part_it.get("caption") or ""):
                        continue
                    if now is not None:
                        ah = age_hours(part_it, now)
                        if ah is not None and ah > 45 * 24:
                            continue
                chosen.append(part_it)
            if not chosen:
                chosen = [it]
            chosen.sort(key=lambda x: (int(x.get("series_part") or 0), str(x.get("timestamp") or "")))
            chosen = chosen[:5]
            peak = max(float(x.get("rank_score", x.get("score", 0)) or 0) for x in chosen)
            groups.append((peak, chosen))
            for x in chosen:
                if x.get("id"):
                    emitted_ids.add(x["id"])
        else:
            sc = float(it.get("rank_score", it.get("score", 0)) or 0)
            groups.append((sc, [it]))
            if rid:
                emitted_ids.add(rid)

    groups.sort(key=lambda g: g[0], reverse=True)
    out: list[dict] = []
    hard_cap = (max_total + 4) if max_total else None
    for _, grp in groups:
        if max_total and len(out) >= max_total:
            break
        if hard_cap and len(out) + len(grp) > hard_cap and len(out) > 0:
            # Don't slice a multi-part story in half; skip if it won't fit cleanly
            if len(grp) > 1:
                continue
            break
        out.extend(grp)
    return out


def score(m: dict, now: datetime, followers: int | None = None) -> float:
    """Engagement velocity weighted toward comments (debate/share signal), with soft
    sub-linear follower scaling so BOTH rising small-account breakouts AND mega-viral
    100K-like hits rank at the top, while low-engagement flops sink."""
    likes = effective_likes(m)
    comments = m.get("comments_count") or 0
    ah = age_hours(m, now)
    age_h = 72.0 if ah is None else ah
    s = (likes + 5 * comments) / ((age_h + 2.5) ** 1.05)
    if age_h <= 24:
        s *= 1.65
    elif age_h <= 48:
        s *= 1.4
    elif age_h <= 168:
        s *= 1.15
    elif age_h > 336:
        s *= 0.45
    if followers:
        # Sub-linear damping (power 0.42): rewards small breakouts without crushing 10M-follower mega-hits
        s = s / ((max(followers, 2_000) / 10_000.0) ** 0.42)
    return round(s, 3)


def apply_breakout_multipliers(items: list[dict], now: datetime | None = None) -> list[dict]:
    """Compute TRUE breakout_x without letting 1-year-old posts fake a 700x multiplier on a flop.

    Compares velocity against recent peers AND caps breakout_x by raw engagement vs the
    creator's real median engagement (maturity-adjusted for <36h posts).
    """
    by_src_scores: dict[str, list[float]] = {}
    by_src_recent_scores: dict[str, list[float]] = {}
    by_src_raw: dict[str, list[float]] = {}

    for it in items:
        src = it.get("source", "")
        sc = float(it.get("score", 0))
        by_src_scores.setdefault(src, []).append(sc)
        by_src_raw.setdefault(src, []).append(max(raw_engagement(it), 1.0))
        if now is not None:
            ah = age_hours(it, now)
            if ah is not None and ah <= 24 * 30:
                by_src_recent_scores.setdefault(src, []).append(sc)

    med_scores = {}
    for src, vals in by_src_scores.items():
        rec = by_src_recent_scores.get(src) or []
        pool = rec if len(rec) >= 3 else vals
        med_scores[src] = max(statistics.median(pool), 0.05)
    med_raw = {src: max(statistics.median(vals), 1.0) for src, vals in by_src_raw.items() if vals}

    for it in items:
        src = it.get("source", "")
        sc = float(it.get("score", 0))
        score_ratio = sc / med_scores.get(src, 1.0)

        if any("like_count" in x or "comments_count" in x for x in items if x.get("source") == src):
            ah = age_hours(it, now) if now is not None else None
            # Young reels (<36h) are still accumulating likes; give fair maturity credit
            maturity = min(1.0, max(0.22, (ah / 36.0))) if ah is not None else 1.0
            projected_raw = max(raw_engagement(it), 0.0) / maturity
            raw_ratio = projected_raw / med_raw.get(src, 1.0)
            # If timestamps exist across wide age spans, score_ratio inflates wildly; anchor to raw_ratio!
            if ah is not None:
                bx = round(min(score_ratio, max(raw_ratio, 0.05) * 1.35), 2)
            else:
                bx = round(score_ratio if raw_ratio >= 0.8 else min(score_ratio, raw_ratio), 2)
        else:
            bx = round(score_ratio, 2)

        it["breakout_x"] = bx
        it["debate_pct"] = debate_rate(it)
        # Penalize creator flops (bx < 0.55) and boost true breakouts (bx >= 1.5)
        if bx < 0.55:
            mult = max(0.35, bx)
        else:
            mult = min(2.6, max(1.0, bx ** 0.38))
        it["rank_score"] = round(sc * mult, 3)
    return items


def passes_quality_floor(it: dict, now: datetime | None, min_likes: int, min_comments: int = 0) -> bool:
    """Reject low-engagement flops, corporate movie trailers, off-niche celebrity/TV/podcast clips & promo spam."""
    cap = it.get("caption") or ""
    if JUNK_CAPTION_RE.search(cap):
        return False
    if min_likes <= 0 and min_comments <= 0:
        return True
    likes = effective_likes(it)
    comments = it.get("comments_count") or 0
    followers = it.get("followers") or 0
    ah = age_hours(it, now) if now is not None else None

    if comments < min_comments:
        return False

    # Reject big-account flops (<0.8% like rate on >150K accounts, or <10K likes on >1M mega-accounts)
    if followers >= 1_000_000 and (ah is None or ah >= 8) and likes < max(min_likes, 10_000):
        return False
    if followers >= 150_000 and (ah is None or ah >= 6) and likes < max(min_likes, followers * 0.008):
        if likes < 15_000:
            return False

    if likes >= min_likes:
        return True

    # Rising small/mid-account fast breakout exception (<48h old with strong velocity & engagement ratio)
    if ah is not None and ah <= 48:
        if likes >= max(600, min_likes * 0.4) and (
            (followers and followers <= 60_000 and likes >= followers * 0.04)
            or (ah <= 12 and likes >= max(900, min_likes * 0.45))
        ):
            return True
    return False


def hook(caption: str | None, n: int = 90) -> str:
    first = (caption or "").strip().splitlines()[0] if (caption or "").strip() else ""
    first = HASHTAG_RE.sub("", first).strip()
    return first[:n] + ("…" if len(first) > n else "")


def pick_hashtags(seeds: list[str], discovered: list[str], log_: dict[str, str],
                  now: datetime, per_run: int, budget: int) -> list[str]:
    """Respect Instagram's limit of `budget` unique hashtags per rolling 7 days."""
    week_ago = now - timedelta(days=7)
    used = {t for t, ts in log_.items() if datetime.fromisoformat(ts) >= week_ago}
    picked: list[str] = []
    seen: set[str] = set()
    remaining = budget - len(used)
    for t in [s.lower().lstrip("#") for s in seeds] + discovered:
        if t in seen or t in SPAM_TAGS or len(picked) >= per_run:
            continue
        seen.add(t)
        if t in used:
            picked.append(t)
        elif remaining > 0:
            picked.append(t)
            remaining -= 1
    return picked


def analyse(items: list[dict], tz: str, exclude: set[str], top_n: int,
            seen_ids: set[str] | None = None, max_per_account: int = 2,
            now: datetime | None = None, max_age_days: int = 14,
            min_likes: int = 0, min_comments: int = 0) -> dict:
    apply_breakout_multipliers(items, now=now)

    # STRICT freshness cutoff: NEVER fall back to year-old or >max_age_days posts!
    fresh_pool: list[dict] = []
    if now is not None and max_age_days > 0:
        cutoff = now - timedelta(days=max_age_days)
        for it in items:
            try:
                if parse_ts(it["timestamp"]) >= cutoff:
                    fresh_pool.append(it)
            except (KeyError, ValueError):
                pass
    else:
        fresh_pool = list(items)

    qualified = [it for it in fresh_pool if passes_quality_floor(it, now, min_likes, min_comments)]
    ranked = sorted(qualified, key=lambda x: x.get("rank_score", x["score"]), reverse=True)

    # Filter out reels already surfaced in previous Trend Radar runs
    seen = seen_ids or set()
    unseen = [it for it in ranked if it.get("id") not in seen]

    # Enforce HARD per-account diversity so one creator never hogs the list
    top: list[dict] = []
    per_src: Counter = Counter()
    for it in unseen:
        src = it.get("source", "")
        if max_per_account > 0 and per_src[src] >= max_per_account:
            continue
        top.append(it)
        per_src[src] += 1
        if len(top) >= top_n:
            break

    # Give top creators up to 6 seats in AI shortlist (enough for full 5-part series) while keeping multi-creator variety
    cand_cap_per_src = max(max_per_account, 2) if max_per_account > 0 else 6
    candidates: list[dict] = []
    cand_src: Counter = Counter()
    cand_target = max(top_n * 3, 32)
    for it in unseen:
        src = it.get("source", "")
        if cand_src[src] >= cand_cap_per_src:
            continue
        candidates.append(it)
        cand_src[src] += 1
        if len(candidates) >= cand_target:
            break

    # Velocity-weighted hashtag mining across fresh winners (not old posts!)
    tag_weights: Counter = Counter()
    tag_counts: Counter = Counter()
    tag_sources: dict[str, set] = {}
    hours: Counter = Counter()
    hashtag_basis = ranked[: max(top_n * 8, 80)] or sorted(
        fresh_pool, key=lambda x: x.get("rank_score", x["score"]), reverse=True
    )[:80]
    for idx, it in enumerate(hashtag_basis):
        tags = set(extract_hashtags(it.get("caption")))
        weight = max(1.0, 20.0 / (idx + 4))
        for t in tags:
            tag_counts[t] += 1
            tag_weights[t] += weight
            tag_sources.setdefault(t, set()).add(it.get("source", ""))
        try:
            hours[parse_ts(it["timestamp"]).astimezone(ZoneInfo(tz)).hour] += 1
        except (KeyError, ValueError):
            pass

    accounts = {s.lstrip("@").replace(".", "").replace("_", "")
                for s in {it.get("source", "") for it in items}}
    multi_source = len({it.get("source") for it in hashtag_basis}) > 1
    ranked_tags = [t for t, _ in tag_weights.most_common(100) if t not in accounts]
    trending_tags = [t for t in ranked_tags if (not multi_source or len(tag_sources.get(t, ())) >= 2)]
    for t in ranked_tags:
        if t not in trending_tags:
            trending_tags.append(t)
    discovered = [t for t in trending_tags if t not in exclude][:25]
    lengths = [len(it.get("caption") or "") for it in top]
    top_hooks = [hook(it.get("caption"), 110) for it in top if hook(it.get("caption"))]
    return {
        "top": top,
        "candidates": candidates,
        "fresh_qualified_count": len(qualified),
        "unseen_remaining": max(0, len(unseen) - len(top)),
        "top_hooks": top_hooks[:12],
        "trending_hashtags": trending_tags[:35],
        "discovered_hashtags": discovered,
        "best_hours": [h for h, _ in hours.most_common(4)],
        "avg_caption_len": int(sum(lengths) / len(lengths)) if lengths else 0,
    }


def suggested_hashtags(result: dict, seeds: list[str], n: int = 25) -> list[str]:
    out: list[str] = []
    for t in result.get("trending_hashtags", []) + [s.lower().lstrip("#") for s in seeds]:
        if t not in out and t not in SPAM_TAGS:
            out.append(t)
    return out[:n]


def _fmt_age_short(it: dict, now_local: datetime) -> str:
    ah = age_hours(it, now_local)
    if ah is None:
        return ""
    if ah < 24:
        return f" 🕒{max(1, int(round(ah)))}h"
    return f" 🕒{int(round(ah / 24))}d"


def format_report(result: dict, queried: list[str], suggested: list[str], now_local: datetime,
                  playbook: dict | None = None, max_age_days: int = 14) -> str:
    lines = [
        f"🔥 <b>Trend Radar v3</b> – {now_local:%d %b %Y} (≤{max_age_days}d fresh viral only)",
        f"Scanned: {len(queried)} creators | Qualified fresh: {result.get('fresh_qualified_count', len(result['top']))} "
        f"| Unseen pool: {result.get('unseen_remaining', 0)}",
        "",
    ]
    if not result["top"]:
        lines.append("No new unseen reels passed the strict freshness & engagement filter this run.")
    for i, it in enumerate(result["top"][:16], 1):
        src = f"@{esc(it['source'][1:])}" if it["source"].startswith("@") else f"#{esc(it['source'])}"
        bx = it.get("breakout_x", 1.0)
        bx_txt = f" 🚀{bx:.1f}x" if bx >= 1.8 else ""
        ai_sc = it.get("ai_viral_score")
        ai_txt = f" 🧠{int(ai_sc)}" if ai_sc is not None else ""
        sp = it.get("series_part")
        part_txt = (" 🎬Final" if sp == 99 else f" 🎬Part {sp}") if sp else ""
        age_txt = _fmt_age_short(it, now_local)
        likes = it.get("like_count")
        if isinstance(likes, int):
            likes_txt = f"{likes:,}"
        elif effective_likes(it) > 0:
            likes_txt = f"~{effective_likes(it):,}(hidden)"
        else:
            likes_txt = "?"
        cmts = it.get("comments_count") or 0
        cmts_txt = f"{cmts:,}" if isinstance(cmts, int) else cmts
        lines.append(
            f"{i}. ⚡{it.get('rank_score', it['score']):.1f}{bx_txt}{ai_txt}{part_txt}{age_txt}  "
            f"❤️{likes_txt} 💬{cmts_txt}  ({src})\n"
            f"   {esc(hook(it.get('caption'))) or '<i>no caption</i>'}\n"
            f"   {it.get('permalink', '')}"
        )

    if playbook:
        lines.append("")
        if playbook.get("why_trending"):
            lines.append(f"🧠 <b>Why #1 is exploding:</b> {esc(playbook['why_trending'])}")
        if playbook.get("hook_templates"):
            lines.append("<b>Hook formulas to deploy today:</b>")
            for h in playbook["hook_templates"][:3]:
                lines.append(f"  • {esc(h)}")
        if playbook.get("seo_keywords"):
            lines.append("<b>Reels Search SEO:</b> " + ", ".join(esc(k) for k in playbook["seo_keywords"][:8]))

    if result["best_hours"]:
        lines += ["", "<b>Hot posting hours (IST):</b> " + ", ".join(f"{h:02d}:00" for h in result["best_hours"])]
    tags_to_show = suggested[:25]
    lines += [
        "",
        f"<b>Trending Hashtags ({len(tags_to_show)} high-velocity tags):</b>",
        " ".join("#" + esc(t.lstrip("#")) for t in tags_to_show),
    ]
    return "\n".join(lines)


# ------------------------------------------------------------------ Open Google Search for IG (Serper / Tavily)
def _extract_handles_from_text(url: str, title: str = "", snippet: str = "") -> list[str]:
    """Extract clean Instagram @handles from Google search result URLs, titles, and snippets."""
    found: list[str] = []
    # 1. URL forms: instagram.com/<handle>/reel/... or instagram.com/<handle>/
    for m in re.findall(r"instagram\.com/([A-Za-z0-9._]{2,30})(?:/|\?|$)", url or ""):
        ml = m.lower().strip(".")
        if ml not in BAD_IG_PATHS and re.fullmatch(r"[a-z0-9._]{2,30}", ml):
            found.append(ml)
    # 2. Title form: "Creator Name (@handle) • Instagram" or "handle on Instagram:"
    for m in re.findall(r"\(@([A-Za-z0-9._]{2,30})\)", title or ""):
        ml = m.lower().strip(".")
        if ml not in BAD_IG_PATHS:
            found.append(ml)
    m_on = re.match(r"^\s*([A-Za-z0-9._]{3,30})\s+on\s+Instagram\b", title or "", re.IGNORECASE)
    if m_on:
        ml = m_on.group(1).lower().strip(".")
        if ml not in BAD_IG_PATHS:
            found.append(ml)
    # 3. @mentions in title & snippet
    for m in extract_mentions(f"{title} {snippet}"):
        if m not in BAD_IG_PATHS and re.fullmatch(r"[a-z0-9._]{2,30}", m):
            found.append(m)
    return list(dict.fromkeys(found))


def search_google_for_ig(
    known: set[str],
    *,
    serper_key: str = "",
    tavily_key: str = "",
    run_seed: int = 0,
    max_queries: int = 5,
    queries: list[str] | None = None,
    session=None,
) -> list[str]:
    """Search the open internet (Google via Serper.dev or Tavily, Past 7 Days) for viral
    Instagram Reels & rising creators across our niche — breaking free of any fixed handle list."""
    if not (serper_key or tavily_key):
        return []
    import requests
    s = session or requests.Session()
    qpool = queries or GOOGLE_SEARCH_QUERIES
    n_q = len(qpool)
    start = (run_seed * max_queries) % n_q
    picked = [qpool[(start + i) % n_q] for i in range(min(max_queries, n_q))]

    discovered: list[str] = []
    for idx, q in enumerate(picked):
        results: list[tuple[str, str, str]] = []
        clean_q = re.sub(r"\bsite:\S+\s*", "", q).strip()
        # 1. Prefer Tavily (supports native include_domains=["instagram.com"] + days=7)
        if tavily_key:
            try:
                r = s.post(
                    "https://api.tavily.com/search",
                    headers={"Content-Type": "application/json"},
                    json={
                        "api_key": tavily_key,
                        "query": clean_q,
                        "include_domains": ["instagram.com"],
                        "max_results": 20,
                        "days": 7,
                    },
                    timeout=15,
                )
                if r.status_code < 400:
                    for item in r.json().get("results") or []:
                        results.append((item.get("url", ""), item.get("title", ""), item.get("content", "")))
                else:
                    log.warning("Tavily HTTP %d for query %d: %s", r.status_code, idx, r.text[:120])
            except Exception as exc:  # noqa: BLE001
                log.warning("Tavily query failed: %s", exc)
        # 2. Serper.dev Google Search (strip site:/OR/quotes which Serper free tier blocks)
        if serper_key and (not results or idx < 2):
            try:
                serper_q = re.sub(r'\s+', ' ', re.sub(r'["()]|\bOR\b', ' ', clean_q)).strip()
                gl = "in" if any(k in serper_q.lower() for k in ("pisachini", "pishachini", "chudail", "indian", "kahani")) else "us"
                r = s.post(
                    "https://google.serper.dev/search",
                    headers={"X-API-KEY": serper_key, "Content-Type": "application/json"},
                    json={"q": f"instagram reel {serper_q}", "num": 20, "tbs": "qdr:w", "gl": gl},
                    timeout=15,
                )
                if r.status_code < 400:
                    for item in r.json().get("organic") or []:
                        results.append((item.get("link", ""), item.get("title", ""), item.get("snippet", "")))
                else:
                    log.warning("Serper HTTP %d for query %d: %s", r.status_code, idx, r.text[:120])
            except Exception as exc:  # noqa: BLE001
                log.warning("Serper query failed: %s", exc)

        for url, title, snippet in results:
            for h in _extract_handles_from_text(url, title, snippet):
                if h not in known and h not in discovered and not NON_NICHE_HANDLE_RE.search(h):
                    discovered.append(h)
    return discovered[:60]


# ------------------------------------------------------------------ Live Internet Scraper (Optional)
def scrape_web_creators(known: set[str], run_seed: int = 0, max_queries: int = 6) -> list[str]:
    """Scrape live trending YouTube Shorts ('This Week' & 'This Month') across our niche queries
    and extract creators' linked Instagram handles directly from their channel pages."""
    import requests
    ua = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
    headers = {"User-Agent": ua, "Accept-Language": "en-US,en;q=0.9"}

    # Rotate through WEB_DISCOVERY_QUERIES across runs so every run explores fresh territory
    n_q = len(WEB_DISCOVERY_QUERIES)
    start = (run_seed * max_queries) % n_q
    picked_queries = [WEB_DISCOVERY_QUERIES[(start + i) % n_q] for i in range(min(max_queries, n_q))]
    # sp=EgQIAxAB -> This week, sp=EgQIBBAB -> This month
    sp_filters = ["EgQIAxAB", "EgQIBBAB"]

    def fetch_yt_handles(idx_q: tuple[int, str]) -> list[str]:
        idx, q = idx_q
        sp = sp_filters[idx % len(sp_filters)]
        try:
            r = requests.get("https://www.youtube.com/results",
                             params={"search_query": q, "sp": sp},
                             headers=headers, timeout=8)
            if r.status_code == 200:
                return list(dict.fromkeys(h.lower() for h in re.findall(r"/@([A-Za-z0-9._\-]{3,30})", r.text)))[:10]
        except Exception:  # noqa: BLE001
            pass
        return []

    with ThreadPoolExecutor(max_workers=6) as ex:
        yt_handles = list(dict.fromkeys(
            h for sub in ex.map(fetch_yt_handles, enumerate(picked_queries)) for h in sub
        ))

    def resolve_ig_from_yt(yh: str) -> list[str]:
        cands: list[str] = []
        # 1. Scrape explicit linked Instagram profile URL from YouTube channel page
        try:
            r = requests.get(f"https://www.youtube.com/@{yh}", headers=headers, timeout=6)
            if r.status_code == 200:
                dec = urllib.parse.unquote(r.text)
                for m in re.findall(r"instagram\.com/([A-Za-z0-9._]{3,30})", dec):
                    ml = m.lower().strip(".")
                    if ml not in BAD_IG_PATHS and re.fullmatch(r"[a-z0-9._]{3,30}", ml):
                        cands.append(ml)
        except Exception:  # noqa: BLE001
            pass
        # 2. Cross-platform handle variants (most faceless Reels/Shorts creators share the same handle)
        for v in (yh.replace("-", "_"), yh.replace("-", "."), yh.replace("-", "")):
            if re.fullmatch(r"[a-z0-9._]{3,30}", v):
                cands.append(v)
            for suf in ("yt", "_yt", ".yt", "official", "_official", "shorts", "_shorts"):
                if v.endswith(suf) and len(v) - len(suf) >= 4:
                    stripped = v[: -len(suf)].rstrip("._")
                    if re.fullmatch(r"[a-z0-9._]{3,30}", stripped):
                        cands.append(stripped)
        return cands[:3]

    with ThreadPoolExecutor(max_workers=8) as ex:
        extracted = [u for sub in ex.map(resolve_ig_from_yt, yt_handles[:32]) for u in sub]

    out: list[str] = []
    for u in extracted:
        if u not in known and u not in out and re.fullmatch(r"[a-z0-9._]{3,30}", u):
            out.append(u)
    return out[:45]


# ------------------------------------------------------------------ High-Intelligence AI Engine
def _gemini_text(api_key: str, prompt: str, model: str | list[str] = DEFAULT_AI_MODELS,
                 use_search: bool = False, session=None, timeout: int = 35,
                 max_output_tokens: int = 8192, json_mode: bool = False,
                 response_schema: dict | None = None, retry_delay: float = 2.0) -> str:
    """Cascade across top Gemini 3 / Gemini 4 models. When `json_mode=True`, validates that
    the returned text actually parses as JSON BEFORE accepting it — if a model truncates or
    emits invalid JSON, automatically falls through to the next model in the cascade!"""
    import requests
    s = session or requests.Session()
    models = [model] if isinstance(model, str) else list(model)
    for m_fallback in DEFAULT_AI_MODELS:
        if m_fallback not in models:
            models.append(m_fallback)

    headers = {"x-goog-api-key": api_key}
    last_err = "no models tried"

    for idx, m_name in enumerate(models):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{m_name}:generateContent"
        gen_cfg: dict = {"maxOutputTokens": max_output_tokens}
        if json_mode:
            gen_cfg["responseMimeType"] = "application/json"
            if response_schema:
                gen_cfg["responseSchema"] = response_schema
        if any(k in m_name for k in ("gemini-4", "gemini-3-flash", "gemini-3.5-flash")) and "lite" not in m_name:
            # Keep thinking budget compact in JSON mode so output tokens are never starved
            gen_cfg["thinkingConfig"] = {"thinkingBudget": 512 if json_mode else 1024}

        attempts = [True, False] if (use_search and idx == 0 and not json_mode) else [False]
        for with_search in attempts:
            body: dict = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": dict(gen_cfg),
            }
            if with_search:
                body["tools"] = [{"google_search": {}}]
            try:
                r = s.post(url, headers=headers, json=body, timeout=timeout)
            except Exception as exc:  # noqa: BLE001
                last_err = f"{m_name}: {exc}"
                break
            if with_search and r.status_code in (400, 403, 429, 503):
                continue
            # Retry transient 429/503 once after short backoff before cascading to the next model
            if not with_search and r.status_code in (429, 503) and retry_delay > 0:
                time.sleep(retry_delay)
                try:
                    r = s.post(url, headers=headers, json=body, timeout=timeout)
                except Exception as exc:  # noqa: BLE001
                    last_err = f"{m_name}: {exc}"
                    break
            if r.status_code == 400 and ("thinkingConfig" in str(r.text) or "responseSchema" in str(r.text)):
                body["generationConfig"].pop("thinkingConfig", None)
                if "responseSchema" in str(r.text):
                    body["generationConfig"].pop("responseSchema", None)
                try:
                    r = s.post(url, headers=headers, json=body, timeout=timeout)
                except Exception as exc:  # noqa: BLE001
                    last_err = f"{m_name}: {exc}"
                    break
            if r.status_code >= 400:
                last_err = f"{m_name} HTTP {r.status_code}: {r.text[:200]}"
                break
            parts = r.json().get("candidates", [{}])[0].get("content", {}).get("parts", [])
            txt = "\n".join(p["text"] for p in parts if "text" in p and not p.get("thought")).strip()
            if not txt:
                last_err = f"{m_name}: empty response"
                break
            if json_mode:
                m_json = re.search(r"\{.*\}", txt, re.DOTALL)
                if not m_json:
                    last_err = f"{m_name}: no JSON object in response"
                    break
                cleaned = re.sub(r",\s*([\]}])", r"\1", m_json.group(0))
                try:
                    json.loads(cleaned, strict=False)
                    txt = cleaned
                except Exception as exc:  # noqa: BLE001
                    log.warning("Model %s returned malformed JSON (%s) – cascading to next model", m_name, exc)
                    last_err = f"{m_name} JSON error: {exc}"
                    break
            if idx > 0:
                log.info("AI cascade succeeded with model %s", m_name)
            return txt
    raise RuntimeError(f"Gemini cascade failed ({last_err})")


def discover_accounts_with_gemini(api_key: str, niche: str, known: set[str],
                                  model: str | list[str] = DEFAULT_AI_MODELS,
                                  session=None) -> list[str]:
    """Multi-bucket viral Instagram Reels creator scout using top Gemini models."""
    prompt = (
        f"You are a viral short-form video researcher for Instagram Reels. Target niche: {niche}.\n"
        "List 45 real, active, high-engagement Instagram Reels creator usernames across these 5 viral buckets:\n"
        "  1. Stickman horror, stickman survival choices, 'What would you do?' interactive animated stories\n"
        "  2. 3D POV disaster / survival / 'What if' simulations & mind-blowing 3D explainers\n"
        "  3. Night-shift rules, creepy urban legends & uncanny/dark animated horror stories\n"
        "  4. High-retention episodic ('Part 1 / Part 2') plot-twist animated storytime creators\n"
        "  5. Surreal / dystopian / sci-fi short animation creators regularly hitting 50K-1M+ likes\n\n"
        "STRICT EXCLUSIONS:\n"
        "- NO corporate movie studios or TV networks (no pixar, disney, dreamworks, illumination, adultswim, netflix)\n"
        "- NO gaming/GTA/Minecraft/RPG comedy doodle skits (no circletoonsig, alanbecker, terminalmontage)\n"
        "- NO brainrot 'Lowest to Highest IQ' ragdoll meme channels (no agbap_s) or silent AI-video showcase accounts\n"
        "- NO cute wholesome toddler/couple doodle webcomics\n"
        f"- Exclude already known handles: {', '.join(sorted(known)[:140])}\n\n"
        "Reply ONLY with raw Instagram usernames, one per line, without @ or numbering."
    )
    text = _gemini_text(api_key, prompt, model=model, use_search=True, session=session,
                        timeout=35, max_output_tokens=4096)
    out = []
    for line in text.splitlines():
        u = line.strip().lstrip("-*•0123456789. ").lstrip("@").strip().lower()
        if re.fullmatch(r"[a-z0-9._]{2,30}", u) and u not in known and u not in out and u not in BAD_IG_PATHS:
            out.append(u)
    return out[:45]


def summarise_own_winners(ig, now: datetime, top_k: int = 4, limit: int = 6) -> list[dict]:
    """Pull our own page's live Reel Insights (views, reach, replay_x, likes, saves, shares)
    so Trend Radar learns directly from what actually explodes on OUR account."""
    if not hasattr(ig, "own_reel_insights"):
        return []
    try:
        own = ig.own_reel_insights(limit=limit)
    except Exception as exc:  # noqa: BLE001
        log.info("own_reel_insights unavailable: %s", exc)
        return []

    scored: list[dict] = []
    for m in own:
        views = int(m.get("views") or 0)
        reach = int(m.get("reach") or 0)
        likes = int(m.get("like_count") or 0)
        cmts = int(m.get("comments_count") or 0)
        saves = int(m.get("saved") or 0)
        shares = int(m.get("shares") or 0)
        replay_x = float(m.get("replay_x") or (round(views / reach, 2) if views and reach else 0.0))
        ah = age_hours(m, now) or 24.0
        perf = (views + 25 * likes + 60 * (cmts + saves + shares)) / ((ah + 2.0) ** 0.75)
        if replay_x >= 1.35:
            perf *= min(1.6, replay_x)
        if views >= 300 or likes >= 10:
            scored.append({
                "id": m.get("id"),
                "permalink": m.get("permalink", ""),
                "hook": hook(m.get("caption"), 115),
                "views": views,
                "reach": reach,
                "replay_x": replay_x,
                "likes": likes,
                "comments": cmts,
                "saves": saves,
                "shares": shares,
                "perf_score": round(perf, 2),
            })
    scored.sort(key=lambda x: (x["perf_score"], x["views"], x["likes"]), reverse=True)
    return scored[:top_k]


def refresh_dynamic_seeds(
    api_key: str,
    niche: str,
    *,
    serper_key: str = "",
    tavily_key: str = "",
    own_winners: list[dict] | None = None,
    model: str | list[str] = DEFAULT_AI_MODELS,
    session=None,
) -> tuple[list[str], list[str]]:
    """Self-evolving AI Auto-Seeds: uses Tavily/Serper live web buzz + your own top-performing
    Reels to generate fresh trending hashtags (for Meta ig_hashtag_search) and fresh search
    queries (for Tavily/Serper) so nothing is ever stuck on hardcoded seeds."""
    if not api_key:
        return [], []
    import requests
    s = session or requests.Session()
    snippets: list[str] = []

    if tavily_key:
        try:
            r = s.post(
                "https://api.tavily.com/search",
                headers={"Content-Type": "application/json"},
                json={
                    "api_key": tavily_key,
                    "query": "viral trending instagram reels animated horror story folklore stickman hashtags this week",
                    "max_results": 8,
                    "days": 7,
                },
                timeout=12,
            )
            if r.status_code < 400:
                for it in r.json().get("results") or []:
                    snippets.append(f"- {it.get('title', '')}: {(it.get('content') or '')[:160]}")
        except Exception as exc:  # noqa: BLE001
            log.warning("Tavily dynamic seed lookup failed: %s", exc)

    if serper_key and len(snippets) < 4:
        try:
            r = s.post(
                "https://google.serper.dev/search",
                headers={"X-API-KEY": serper_key, "Content-Type": "application/json"},
                json={"q": "trending instagram reels animated horror story hashtags", "num": 8, "tbs": "qdr:w"},
                timeout=12,
            )
            if r.status_code < 400:
                for it in r.json().get("organic") or []:
                    snippets.append(f"- {it.get('title', '')}: {(it.get('snippet') or '')[:160]}")
        except Exception as exc:  # noqa: BLE001
            log.warning("Serper dynamic seed lookup failed: %s", exc)

    own_txt = ""
    if own_winners:
        own_txt = "\nOur account's proven winning Reels:\n" + "\n".join(
            f"- {w.get('views', 0):,} views: {w.get('hook', '')}" for w in own_winners[:3]
        )
    web_txt = ("\nLive web buzz (past 7 days):\n" + "\n".join(snippets[:8])) if snippets else ""

    prompt = (
        f"You are an Instagram Reels trend forecaster for this niche: {niche}.\n"
        + own_txt + web_txt + "\n\n"
        "Generate fresh, high-reach, currently rising discovery seeds (no spam like f4f/l4l, no gaming/GTA/Minecraft/IQ memes):\n"
        '1. "hashtags": 15 single-word Instagram hashtags WITHOUT # to query via Meta ig_hashtag_search '
        "(mix of Indian folklore/supernatural horror like pisachini/chudail/bhoot, interactive dilemma/what-would-you-do, "
        "stickman/3D survival horror, and trending storytime formats).\n"
        '2. "queries": 8 clean natural-language search phrases (4-7 words each, NO quotes, NO site:, NO OR) '
        "to find brand-new viral Instagram Reels via Tavily & Serper Google Search.\n"
        "Return ONLY valid JSON."
    )
    schema = {
        "type": "OBJECT",
        "properties": {
            "hashtags": {"type": "ARRAY", "items": {"type": "STRING"}},
            "queries": {"type": "ARRAY", "items": {"type": "STRING"}},
        },
        "required": ["hashtags", "queries"],
    }
    raw = _gemini_text(api_key, prompt, model=model, use_search=False, session=s,
                       timeout=35, max_output_tokens=2048, json_mode=True, response_schema=schema)
    parsed = json.loads(raw, strict=False)
    tags = [
        re.sub(r"[^a-z0-9_]", "", str(t).lower().lstrip("#"))
        for t in (parsed.get("hashtags") or [])
    ]
    tags = [t for t in dict.fromkeys(tags) if len(t) > 2 and t not in SPAM_TAGS][:18]
    queries = [
        re.sub(r"\s+", " ", re.sub(r'site:\S+|["()]|\bOR\b', " ", str(q))).strip()
        for q in (parsed.get("queries") or [])
    ]
    queries = [q for q in dict.fromkeys(queries) if len(q) >= 8][:10]
    return tags, queries


def ai_curate_and_rerank(api_key: str, candidates: list[dict], top_n: int, niche: str,
                         max_per_account: int = 2, model: str | list[str] = DEFAULT_AI_MODELS,
                         now: datetime | None = None, own_winners: list[dict] | None = None,
                         session=None) -> tuple[list[dict], dict]:
    """Use high-intelligence Gemini as a ruthless Viral Acquisitions Director + Playbook strategist
    in ONE high-token (8192) call:
      - Rejects boring, off-niche, promo, movie-trailer, or cute non-hook videos
      - Scores each reel 0-100 on scroll-stopping hook + watch-time loop + comment/share trigger
      - Blends real IG velocity with AI viral hook score to pick the ultimate top_n reels
      - Produces today's Viral Playbook + 20 high-reach trending hashtags.
    """
    if not api_key or not candidates:
        return candidates[:top_n], {}

    shortlist = candidates[: min(len(candidates), 32)]
    lines = []
    for idx, it in enumerate(shortlist):
        ah = age_hours(it, now) if now is not None else None
        age_s = f"{ah:.1f}h" if ah is not None else "?"
        cap = (it.get("caption") or "").replace("\n", " ").strip()[:240]
        p_num = extract_part_number(it.get("caption"))
        p_tag = f", part={p_num}" if p_num else ""
        lines.append(
            f"[{idx}] {it.get('source')} (followers={it.get('followers') or '?'}, age={age_s}, "
            f"likes={effective_likes(it)}, comments={it.get('comments_count') or 0}, "
            f"velocity={it.get('rank_score', it.get('score', 0))}, breakout={it.get('breakout_x', 1)}x{p_tag}) "
            f"| caption: {cap}"
        )

    own_block = ""
    if own_winners:
        w_lines = [
            f"  * {w['views']:,} views ({w['replay_x']}x replay, {w['likes']} likes): \"{w['hook']}\""
            for w in own_winners[:3]
        ]
        own_block = (
            "\nPROVEN WINNING CONTENT DNA ON OUR OWN ACCOUNT (match this exact high-performing archetype!):\n"
            + "\n".join(w_lines)
            + "\nNotice what explodes for our audience: SELF-CONTAINED high-stakes moral/money/life-or-death choice dilemmas "
              "('$10,000,000 or save...', Option A vs B deadly consequences), standalone dark plot-twist stickman/animated stories, "
              "and instant 1-second danger/horror hooks. Give +15 to +25 bonus points to candidates matching this exact DNA!\n"
        )

    prompt = (
        "You are an elite Instagram Reels Viral Acquisitions Director & Growth Strategist.\n"
        f"Target page niche: {niche}\n"
        + own_block + "\n"
        "Review these fresh, math-qualified Instagram Reels candidates:\n"
        + "\n".join(lines) + "\n\n"
        "TASK 1 — RUTHLESS QUALITY FILTER & VIRAL SCORING (ONLY PREMIUM NARRATED STORIES & 3D EXPLAINERS):\n"
        "WE ONLY ACCEPT THREE PREMIUM CONTENT TYPES:\n"
        "  (A) Narrated interactive POV / high-stakes dilemma / dark plot-twist animated stories ('What would you do?', '$10M or save...', 'Your family forgot you...', 'Everyone got the text except me')\n"
        "  (B) Supernatural / Indian folklore / haunted animated horror stories & multi-part Hindi/English series (e.g. Pisachini / Pishachini, chudail/haunted village 3D/2D horror, night-shift scary rules — KEEP ALL PARTS 1, 2, 3, 4, 5 so we can post in order!)\n"
        "  (C) Cinema-grade 3D dark / survival / eerie science / crime / disaster explainer stories (like Zack D Films high-performers or 3D survival).\n"
        "For each candidate [idx], set `keep: false` if it is ANY of:\n"
        "  - Celebrities, Bollywood/TV serial clips (Anupamaa, Bigg Boss, JioHotstar, Colors TV, Shehnaaz Gill), lifestyle/love/travel vlogs, or talking-head podcasts (BeerBiceps, Ranveer Show)\n"
        "  - Anime/manga fan-edits, anime memes (Apothecary Diaries, Maomao, Crunchyroll), or crude MS-Paint / white-background doodle comedy & gaming skits (GTA, Minecraft, Sonic, RPG, D&D)\n"
        "  - Sports/football/world-cup history trivia, DIY/engineering/hamster builds, or mundane food/shopping hacks\n"
        "  - Brainrot 'Lowest to Highest IQ' / ragdoll racing / mobile-game meme animations\n"
        "  - Silent stick-fight action clips or AI-generator (Kling/Runway/Sora) visual edits with no narrated story\n"
        "  - Religious, spiritual, devotional, Hindu deity/goddess/tantra/mantra/astrology lectures (we ONLY want fictional animated horror/dilemma stories & 3D explainers!)\n"
        "  - Feel-good cute wildlife/pet trivia with zero suspense, danger, horror, mystery, or dilemma stakes\n"
        "  - Corporate movie/game/TV trailer, studio promo, merch/course ad, or giveaway.\n"
        "IMPORTANT: DO NOT reject Part 1, Part 2, Part 3, Part 4, or Part 5 of a genuine viral horror/dilemma animated story! Keep all valid parts.\n"
        "Aim to keep ONLY genuine Type (A), (B), or (C) bangers (`keep: true` — even if only 5-10 qualify, NEVER keep cheap filler!), and assign `viral_score` (0-100) judging:\n"
        "  - First-2-second curiosity gap / shock / high-stakes dilemma / 'What happens if...' hook (45 pts)\n"
        "  - Watch-time retention / twist / episodic cliffhanger potential (35 pts)\n"
        "  - Comment debate / A-vs-B / DM-share trigger (20 pts).\n\n"
        "TASK 2 — VIRAL PLAYBOOK & 20 TRENDING HASHTAGS:\n"
        "Deconstruct the #1 strongest reel and output 20 high-velocity trending hashtags WITHOUT # "
        "(7 hyper-specific niche hook tags + 7 rising mid-volume story/3D/horror tags + 6 broad high-reach Reels discovery tags; zero spam like f4f/l4l).\n\n"
        "Return ONLY valid JSON (no markdown fences) matching this exact schema:\n"
        "{\n"
        '  "judgments": [{"idx": 0, "keep": true, "viral_score": 91}],\n'
        '  "why_trending": "one sharp sentence explaining the psychological hook driving the top reel",\n'
        '  "hook_templates": ["3 punchy fill-in-the-blank hook formulas (<95 chars each)"],\n'
        '  "seo_keywords": ["8 natural Instagram Reels search phrases viewers type in this niche"],\n'
        '  "best_hashtags": ["20 high-reach trending hashtags without #"]\n'
        "}"
    )

    schema = {
        "type": "OBJECT",
        "properties": {
            "judgments": {
                "type": "ARRAY",
                "items": {
                    "type": "OBJECT",
                    "properties": {
                        "idx": {"type": "INTEGER"},
                        "keep": {"type": "BOOLEAN"},
                        "viral_score": {"type": "INTEGER"},
                    },
                    "required": ["idx", "keep", "viral_score"],
                },
            },
            "why_trending": {"type": "STRING"},
            "hook_templates": {"type": "ARRAY", "items": {"type": "STRING"}},
            "seo_keywords": {"type": "ARRAY", "items": {"type": "STRING"}},
            "best_hashtags": {"type": "ARRAY", "items": {"type": "STRING"}},
        },
        "required": ["judgments", "why_trending", "hook_templates", "seo_keywords", "best_hashtags"],
    }
    raw = _gemini_text(api_key, prompt, model=model, use_search=False, session=session,
                       timeout=45, max_output_tokens=8192, json_mode=True, response_schema=schema)
    m = re.search(r"\{.*\}", raw, re.DOTALL)
    if not m:
        return candidates[:top_n], {}
    cleaned_json = re.sub(r",\s*([\]}])", r"\1", m.group(0))
    parsed = json.loads(cleaned_json, strict=False)

    jmap: dict[int, dict] = {}
    for j in parsed.get("judgments") or []:
        if isinstance(j, dict) and isinstance(j.get("idx"), int):
            jmap[j["idx"]] = j

    kept: list[dict] = []
    for idx, it in enumerate(shortlist):
        j = jmap.get(idx)
        if j is not None and not j.get("keep", True):
            log.info("AI Viral Judge rejected %s (%s): off-niche/boring", it.get("source"), hook(it.get("caption"), 50))
            continue
        ai_sc = float(j.get("viral_score", 70)) if j else 70.0
        ai_sc = max(0.0, min(100.0, ai_sc))
        it["ai_viral_score"] = round(ai_sc, 1)
        base = float(it.get("rank_score", it.get("score", 0)))
        # Blend real engagement velocity with AI viral hook multiplier (0.55x at score 40 -> 1.55x at score 100)
        ai_mult = 0.55 + (ai_sc / 100.0)
        it["rank_score"] = round(base * ai_mult, 3)
        kept.append(it)

    # Safety net: only fall back if AI somehow rejected 100% of candidates
    if not kept:
        kept = list(shortlist[:top_n])

    kept.sort(key=lambda x: x.get("rank_score", x["score"]), reverse=True)

    # Enforce HARD per-account diversity cap (no overflow bypass!)
    final_top: list[dict] = []
    per_src: Counter = Counter()
    for it in kept:
        src = it.get("source", "")
        if max_per_account > 0 and per_src[src] >= max_per_account:
            continue
        final_top.append(it)
        per_src[src] += 1
        if len(final_top) >= top_n:
            break

    playbook: dict = {}
    for k in ("why_trending", "hook_templates", "seo_keywords"):
        if parsed.get(k):
            playbook[k] = parsed[k]
    if isinstance(parsed.get("best_hashtags"), list):
        clean_tags = [
            re.sub(r"[^a-z0-9_]", "", str(t).lower().lstrip("#"))
            for t in parsed["best_hashtags"]
            if str(t).lower().lstrip("#") not in SPAM_TAGS
        ]
        playbook["best_hashtags"] = [t for t in dict.fromkeys(clean_tags) if len(t) > 1][:22]

    return final_top, playbook


def build_viral_playbook(api_key: str, top: list[dict], niche: str,
                         model: str | list[str] = DEFAULT_AI_MODELS, session=None) -> dict:
    """Fallback standalone playbook builder if ai_curate_and_rerank wasn't used."""
    _, pb = ai_curate_and_rerank(api_key, top, len(top), niche, model=model, session=session)
    return pb


# ------------------------------------------------------------------ IO
def append_links_file(path: str, reels: list[dict]) -> int:
    """Append each reel's Instagram permalink to `path` (one URL per line, deduplicated)."""
    if not path:
        return 0
    existing: set[str] = set()
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            existing = {ln.strip().split("?")[0].rstrip("/") for ln in f if ln.strip()}
    new = []
    for it in reels:
        url = (it.get("permalink") or "").strip()
        if not url or "instagram.com/" not in url:
            continue
        key = url.split("?")[0].rstrip("/")
        if key in existing:
            continue
        existing.add(key)
        new.append(url)
    if new:
        with open(path, "a", encoding="utf-8") as f:
            for url in new:
                f.write(url + "\n")
    return len(new)


def merge_today_favourites(data: dict, reels: list[dict], now_local: datetime) -> list[str]:
    """Keep only today's reel links (local day), merged across runs, ranked best-first
    while preserving strict Part 1 -> Part 2 -> Part 3 -> Part 4 order for multi-part series.

    State lives in data["favourites"] = {"day": "YYYY-MM-DD", "scores": {url: rank_score}, "series": {...}}.
    A new day starts a fresh list.
    """
    day = now_local.date().isoformat()
    fav = data.get("favourites") or {}
    if fav.get("day") != day:
        fav = {"day": day, "scores": {}, "series": {}}
    scores: dict[str, float] = fav.setdefault("scores", {})
    series_meta: dict[str, dict] = fav.setdefault("series", {})
    for it in reels:
        url = (it.get("permalink") or "").strip()
        if "instagram.com/" not in url:
            continue
        key = url.split("?")[0].rstrip("/") + "/"
        s = float(it.get("rank_score", it.get("score", 0)) or 0)
        if s > scores.get(key, -1.0):
            scores[key] = round(s, 3)
        if it.get("series_key") and it.get("series_part") is not None:
            series_meta[key] = {
                "key": str(it["series_key"]),
                "part": int(it["series_part"]),
                "ts": str(it.get("timestamp") or ""),
            }
    data["favourites"] = fav

    groups: dict[str, list[tuple[str, float, int, str]]] = {}
    ranked_blocks: list[tuple[float, list[str]]] = []
    for u, sc in scores.items():
        sm = series_meta.get(u)
        if sm and sm.get("key"):
            groups.setdefault(sm["key"], []).append((u, sc, int(sm.get("part", 0)), sm.get("ts", "")))
        else:
            ranked_blocks.append((sc, [u]))
    for g_items in groups.values():
        peak = max(x[1] for x in g_items)
        g_items.sort(key=lambda x: (x[2], x[3], -x[1]))
        ranked_blocks.append((peak, [x[0] for x in g_items]))
    ranked_blocks.sort(key=lambda pair: pair[0], reverse=True)
    return [u for _, urls in ranked_blocks for u in urls]


def load_trends(path: str = TRENDS_FILE) -> dict:
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            txt = f.read().strip()
            if txt:
                return json.loads(txt)
    return {}


def save_trends(data: dict, path: str = TRENDS_FILE) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


def _select_accounts_to_scan(configured: list[str], discovered: list[str], stats: dict,
                             bad: set[str], blocked: set[str], own: str, max_acc: int) -> list[str]:
    """Dynamic meritocratic scheduler (treats configured list as seeds, NOT a ceiling!):
      - ~45% Active Viral Leaders (ranked by recent <14d viral score; dormant accounts sink!)
      - ~35% Fresh Unexplored Discoveries (from live web scrape, AI scout & @mentions)
      - ~20% Rotating Seeds / Due-for-Recheck (oldest checked_at first).
    """
    exclude = bad | blocked | ({own} if own else set())
    all_pool = [u for u in dict.fromkeys(configured + discovered + list(stats)) if u not in exclude]

    fresh = [u for u in dict.fromkeys(configured + discovered) if u not in stats and u not in exclude]
    known = [u for u in all_pool if u in stats]

    # Rank known accounts by recent_score (<14d active velocity), NOT lifetime average!
    leaders = sorted(
        known,
        key=lambda u: (stats[u].get("recent_score", stats[u].get("avg_score", 0)),
                       stats[u].get("recent_count", 0)),
        reverse=True,
    )
    stale_rotation = sorted(known, key=lambda u: stats[u].get("checked_at", ""))

    n_fresh = min(len(fresh), max(6, int(round(max_acc * 0.50))))
    n_leaders = min(len(leaders), max(4, int(round(max_acc * 0.35))))

    order: list[str] = []
    for bucket in (leaders[:n_leaders], fresh[:n_fresh], stale_rotation, fresh[n_fresh:], leaders[n_leaders:]):
        for u in bucket:
            if u not in order and u not in exclude:
                order.append(u)
            if len(order) >= max_acc:
                return order
    return order[:max_acc]


def run_trends(cfg: Config, ig, tg, now: datetime, data: dict) -> dict:
    tcfg = cfg.trends
    seeds = tcfg.get("seed_hashtags", [])
    ai_models = tcfg.get("ai_models") or DEFAULT_AI_MODELS
    max_age_days = int(tcfg.get("max_age_days", 14))
    min_likes = int(tcfg.get("min_likes", 0))
    min_comments = int(tcfg.get("min_comments", 0))
    top_n = int(tcfg.get("top_n", 12))
    max_per_acc = int(tcfg.get("max_per_account", 2))

    log_ = data.setdefault("hashtag_log", {})
    items: dict[str, dict] = {}
    errors: list[str] = []
    serper_key = os.environ.get("SERPER_API_KEY", "").strip()
    tavily_key = os.environ.get("TAVILY_API_KEY", "").strip()
    notes: list[str] = []

    # ---- Self-Evolving AI Auto-Seeds (every 3 days): no hardcoded hashtag/query ceiling! ----
    dynamic_seeds: list[str] = data.get("dynamic_seeds") or []
    dynamic_queries: list[str] = data.get("dynamic_queries") or []
    last_dyn = data.get("dynamic_seeds_at")
    if cfg.gemini_api_key and (
        not dynamic_seeds or not last_dyn or (now - datetime.fromisoformat(last_dyn) > timedelta(days=3))
    ):
        try:
            d_tags, d_queries = refresh_dynamic_seeds(
                cfg.gemini_api_key, tcfg.get("niche", "animation"),
                serper_key=serper_key, tavily_key=tavily_key,
                own_winners=data.get("own_winners") or [], model=ai_models,
            )
            if d_tags:
                dynamic_seeds = d_tags
                data["dynamic_seeds"] = d_tags
            if d_queries:
                dynamic_queries = d_queries
                data["dynamic_queries"] = d_queries
            if d_tags or d_queries:
                data["dynamic_seeds_at"] = now.isoformat()
                notes.append(f"🧬 AI refreshed {len(d_tags)} live hashtags & {len(d_queries)} live search queries.")
        except Exception as exc:  # noqa: BLE001
            log.warning("dynamic AI auto-seeds refresh failed: %s", exc)

    active_seeds = list(dict.fromkeys(dynamic_seeds + [s.lower().lstrip("#") for s in seeds]))

    if os.environ.get("UNBLOCK_HASHTAGS", "").lower() in ("1", "true", "yes"):
        data.pop("hashtag_blocked_until", None)
    blocked_until = data.get("hashtag_blocked_until")
    hashtags_blocked = bool(blocked_until and datetime.fromisoformat(blocked_until) > now)
    queried = [] if hashtags_blocked else pick_hashtags(
        active_seeds, data.get("discovered_hashtags", []), log_, now,
        int(tcfg.get("per_run", 6)), int(tcfg.get("weekly_hashtag_budget", 30)))

    for tag in queried:
        try:
            hid = ig.hashtag_id(tag)
            log_[tag] = now.isoformat()
            if not hid:
                continue
            for edge in ("top_media", "recent_media"):
                for m in ig.hashtag_media(hid, edge):
                    if is_reel(m) and m["id"] not in items:
                        items[m["id"]] = {**m, "source": tag, "score": score(m, now)}
        except Exception as exc:  # noqa: BLE001
            msg = str(exc)
            if "Public Content Access" in msg or "must be reviewed" in msg:
                data["hashtag_blocked_until"] = (now + timedelta(days=7)).isoformat()
                queried = []
                break
            log.warning("hashtag #%s failed: %s", tag, exc)
            errors.append(f"#{tag}: {exc}")

    # ---- Multi-Engine Creator Discovery (Live Web Scrape + AI Scout + @Mention Graph) ----
    bad = set(data.get("bad_competitors", []))
    blocked_acc = {u.lower().lstrip("@") for u in (tcfg.get("blocked_accounts") or [])}
    stats: dict = data.setdefault("competitor_stats", {})
    for b_acc in blocked_acc:
        stats.pop(b_acc, None)

    configured = [u.lower().lstrip("@") for u in (tcfg.get("competitors") or [])
                  if u.lower().lstrip("@") not in blocked_acc]
    discovered = [u for u in data.get("discovered_competitors", [])
                  if u not in bad and u not in blocked_acc]
    own = (tcfg.get("own_username") or "").lower().lstrip("@")

    # 1. Open Google Search for Instagram Reels (Tavily + Serper — Past 7 Days, zero fixed handle list!)
    run_seq = int(data.get("run_seq", 0)) + 1
    data["run_seq"] = run_seq
    if tcfg.get("google_search", True) and (serper_key or tavily_key):
        try:
            known_all = set(configured) | set(discovered) | bad | blocked_acc | set(stats) | ({own} if own else set())
            qpool = list(dict.fromkeys((tcfg.get("google_queries") or []) + dynamic_queries + GOOGLE_SEARCH_QUERIES))
            g_found = search_google_for_ig(
                known_all,
                serper_key=serper_key,
                tavily_key=tavily_key,
                run_seed=run_seq,
                max_queries=int(tcfg.get("google_queries_per_run", 5)),
                queries=qpool,
            )
            if g_found:
                discovered = g_found + [u for u in discovered if u not in g_found]
                notes.append(f"🔎 Live Google Search found {len(g_found)} fresh rising Instagram accounts.")
        except Exception as exc:  # noqa: BLE001
            log.warning("Google IG discovery failed: %s", exc)

    # 1b. Optional YouTube Shorts scraper (OFF by default when web_scrape: false)
    if tcfg.get("web_scrape", False):
        try:
            known_all = set(configured) | set(discovered) | bad | blocked_acc | set(stats) | ({own} if own else set())
            web_found = scrape_web_creators(known_all, run_seed=run_seq, max_queries=6)
            if web_found:
                discovered = web_found + [u for u in discovered if u not in web_found]
                notes.append(f"🌐 Live web scraper queued {len(web_found)} fresh creator candidates.")
        except Exception as exc:  # noqa: BLE001
            log.warning("live web creator scrape failed: %s", exc)

    # 2. High-Intelligence Multi-Bucket AI Account Scout (refills fresh queue automatically)
    untested_count = sum(1 for u in discovered if u not in stats and u not in bad)
    last_ai = data.get("ai_discovery_at")
    if cfg.gemini_api_key and (
        untested_count < 20 or not last_ai or (now - datetime.fromisoformat(last_ai) > timedelta(hours=18))
    ):
        try:
            known_all = set(configured) | set(discovered) | bad | blocked_acc | set(stats) | ({own} if own else set())
            found = discover_accounts_with_gemini(
                cfg.gemini_api_key, tcfg.get("niche", "animation"), known_all, model=ai_models)
            if found:
                discovered = [u for u in found if u not in discovered] + discovered
                data["ai_discovery_at"] = now.isoformat()
                notes.append(f"🤖 AI scout added {len(found)} new creator handles to verify.")
        except Exception as exc:  # noqa: BLE001
            log.warning("AI account discovery failed: %s", exc)

    max_acc = int(tcfg.get("max_competitors_per_run", 48))
    order = _select_accounts_to_scan(configured, discovered, stats, bad, blocked_acc, own, max_acc)

    # Gentle 2-worker Graph scanner (avoids tripping Meta's code=4 burst rate-limit detector
    # and stops immediately if Meta signals a rate limit instead of hammering remaining accounts)
    fresh_cutoff = now - timedelta(days=max(max_age_days, 1)) if max_age_days > 0 else None
    rate_limited = False
    fetched = []
    for i in range(0, len(order), 2):
        if rate_limited:
            break
        batch = order[i : i + 2]

        def fetch_one_account(user: str):
            try:
                return user, ig.business_discovery(user), None
            except Exception as exc:  # noqa: BLE001
                return user, None, str(exc)

        if len(batch) > 1 and len(order) > 4:
            with ThreadPoolExecutor(max_workers=2) as ex:
                res_batch = list(ex.map(fetch_one_account, batch))
        else:
            res_batch = [fetch_one_account(u) for u in batch]
        for user, bd, err_msg in res_batch:
            if err_msg and any(k in err_msg for k in ("code=4 ", "code=17 ", "code=32 ", "request limit reached")):
                rate_limited = True
                errors.append("Instagram API hourly rate limit reached (code=4) – paused remaining lookups safely")
                break
            fetched.append((user, bd, err_msg))

    mention_counts: Counter = Counter()
    scanned: list[str] = []
    newly_verified: list[str] = []
    rejected_accounts: list[str] = []
    configured_set = set(configured)
    was_known_stats = set(stats)

    for user, bd, err_msg in fetched:
        if err_msg is not None or bd is None:
            msg = err_msg or "empty response"
            if any(code in msg for code in ("code=110", "Invalid user", "Cannot find", "code=100")):
                bad.add(user)
            else:
                errors.append(f"@{user}: {msg[:120]}")
            continue
        media_list = (bd.get("media") or {}).get("data", [])
        ok_niche, reason = is_niche_account(user, bd, media_list, is_curated=(user in configured_set))
        if not ok_niche:
            log.info("Account niche gate rejected @%s (%s) – quarantined permanently", user, reason)
            bad.add(user)
            stats.pop(user, None)
            rejected_accounts.append(user)
            continue
        scanned.append(user)
        followers = bd.get("followers_count")
        all_scores: list[float] = []
        recent_scores: list[float] = []
        for m in media_list:
            mention_counts.update(set(extract_mentions(m.get("caption"))))
            if is_reel(m) and m["id"] not in items:
                s = score(m, now, followers)
                all_scores.append(s)
                if fresh_cutoff is not None:
                    try:
                        if parse_ts(m["timestamp"]) >= fresh_cutoff:
                            recent_scores.append(s)
                    except (KeyError, ValueError):
                        pass
                items[m["id"]] = {**m, "source": f"@{user}", "followers": followers, "score": s}
        top_recent = sorted(recent_scores, reverse=True)[:3]
        recent_score = round(sum(top_recent) / len(top_recent), 3) if top_recent else 0.0
        stats[user] = {
            "followers": followers,
            "avg_score": round(sum(all_scores) / len(all_scores), 3) if all_scores else 0,
            "recent_score": recent_score,
            "recent_count": len(recent_scores),
            "checked_at": now.isoformat(timespec="seconds"),
        }
        if user not in was_known_stats and user not in configured_set and recent_score > 0:
            newly_verified.append(user)

    if rejected_accounts:
        notes.append(f"🛡️ Niche gate blocked {len(rejected_accounts)} off-niche account(s): "
                     + " ".join("@" + esc(u) for u in rejected_accounts[:6]))

    known = set(configured) | set(discovered) | bad | blocked_acc | ({own} if own else set())
    new_mentions = [u for u, _ in mention_counts.most_common()
                    if u not in known and u not in BAD_IG_PATHS and not NON_NICHE_HANDLE_RE.search(u)]
    data["discovered_competitors"] = list(dict.fromkeys(
        new_mentions + [u for u in discovered if u not in bad and not NON_NICHE_HANDLE_RE.search(u)]
    ))[:250]
    data["bad_competitors"] = sorted(bad)[:1000]
    if newly_verified:
        notes.append("Active new creators verified: " + " ".join("@" + esc(u) for u in newly_verified[:8]))
    elif new_mentions:
        notes.append("New accounts discovered: " + " ".join("@" + esc(u) for u in new_mentions[:8]))

    # Prune old seen_reel_ids (>seen_ttl_days) so previously shown reels are never duplicated
    seen_map: dict[str, str] = data.get("seen_reel_ids") or {}
    seen_ttl = int(tcfg.get("seen_ttl_days", 30))
    seen_cutoff = now - timedelta(days=seen_ttl)
    seen_map = {rid: ts for rid, ts in seen_map.items() if datetime.fromisoformat(ts) >= seen_cutoff}

    # Safety guard: if Meta rate-limited the run and 0 reels were fetched, NEVER wipe out
    # previously saved `top` or Drive's `Favourite Reels.txt`!
    if rate_limited and not items and data.get("top"):
        log.warning("Meta rate-limited with 0 items fetched – preserving existing %d top reels", len(data["top"]))
        tg.send_message(
            cfg.telegram_user_id,
            "⏳ <b>Trend Radar</b>: Instagram Graph API hourly quota is cooling down (code=4). "
            f"Kept your existing <b>{len(data['top'])}</b> ranked reels intact.",
        )
        return data

    exclude = {s.lower().lstrip("#") for s in seeds} | set(queried)
    result = analyse(
        list(items.values()), cfg.timezone, exclude, top_n,
        seen_ids=set(seen_map),
        max_per_account=max_per_acc,
        now=now,
        max_age_days=max_age_days,
        min_likes=min_likes,
        min_comments=min_comments,
    )

    # ---- Live Own-Account Performance Feedback Loop (cached 12h to save Meta API quota) ----
    own_winners = data.get("own_winners") or []
    last_own = data.get("own_winners_at")
    if not own_winners or not last_own or (now - datetime.fromisoformat(last_own) > timedelta(hours=12)):
        fresh_own = summarise_own_winners(ig, now)
        if fresh_own:
            own_winners = fresh_own
            data["own_winners"] = own_winners
            data["own_winners_at"] = now.isoformat(timespec="seconds")
    if own_winners:
        best_w = own_winners[0]
        if best_w.get("views"):
            notes.append(
                f"📈 Learned from your top reel (<b>{best_w['views']:,} views</b>, {best_w.get('replay_x', 0)}x replay): "
                f"<i>{esc(best_w.get('hook', '')[:65])}</i>"
            )

    # ---- High-Intelligence AI Viral Judge & Re-Ranker + Playbook ----
    playbook = data.get("ai_playbook") or {}
    if cfg.gemini_api_key and result.get("candidates"):
        try:
            curated_top, pb = ai_curate_and_rerank(
                cfg.gemini_api_key, result["candidates"], top_n,
                tcfg.get("niche", "animation"), max_per_account=max_per_acc,
                model=ai_models, now=now, own_winners=own_winners,
            )
            if curated_top:
                result["top"] = curated_top
            if pb:
                playbook = pb
                log.info("AI Viral Judge curated %d top reels & generated %d hashtags",
                         len(result["top"]), len(pb.get("best_hashtags", [])))
        except Exception as exc:  # noqa: BLE001
            log.warning("AI Viral Judge failed (%s) – fail-closed to curated niche creators only", exc)
            curated_sources = {f"@{u}" for u in configured_set}
            curated_pool = [it for it in result.get("candidates", result["top"]) if it.get("source") in curated_sources]
            if curated_pool:
                curated_pool.sort(key=lambda x: x.get("rank_score", x["score"]), reverse=True)
                result["top"] = curated_pool[:top_n]
            else:
                result["top"] = [it for it in result["top"] if it.get("source") in curated_sources]
            notes.append("🛡️ AI Viral Judge was temporarily unavailable — kept curated niche creators only (fail-closed).")

    # ---- Multi-Part Series Ordering (always Part 1 -> Part 2 -> Part 3 -> Part 4 in exact sequence!) ----
    result["top"] = order_series_parts(
        result["top"], list(items.values()), seen_ids=set(seen_map), max_total=top_n, now=now,
    )
    result["top_hooks"] = [hook(it.get("caption"), 110) for it in result["top"] if hook(it.get("caption"))][:12]

    # Mark newly shown top reels as seen so the next run picks brand-new viral reels
    for it in result["top"]:
        if it.get("id"):
            seen_map[it["id"]] = now.isoformat(timespec="seconds")
    links_path = tcfg.get("links_file", "links.txt")
    try:
        added = append_links_file(links_path, result["top"])
        log.info("saved %d new reel link(s) to %s", added, links_path)
    except OSError as exc:
        log.warning("could not write links file: %s", exc)

    try:
        drive_name = (tcfg.get("drive_links_file") or "").strip()
        file_id = os.environ.get("LINKS_FILE_ID", "").strip()
        drive = None
        if (drive_name or file_id) and cfg.google_sa_info:
            from .drive import DriveClient
            drive = DriveClient(cfg.google_sa_info)
            if not file_id:
                file_id = drive.find_file(drive_name)
            # File emptied (links used up) -> start a fresh ranked list, don't re-add old ones
            if file_id and not drive.read_text(file_id).strip():
                data.pop("favourites", None)
        ranked_links = merge_today_favourites(data, result["top"], now.astimezone(ZoneInfo(cfg.timezone)))
        if drive and ranked_links:
            if file_id:
                drive.write_text(file_id, "\n".join(ranked_links) + "\n")
                log.info("wrote %d ranked link(s) for today to Drive file '%s'",
                         len(ranked_links), drive_name or file_id)
            else:
                notes.append(f"Could not find Drive file '{esc(drive_name)}' – share it with the bot's "
                             "service account (or put it inside the reels folder).")
    except Exception as exc:  # noqa: BLE001
        log.warning("could not append links to Drive file: %s", exc)

    sugg = suggested_hashtags(result, seeds, n=25)
    merged_tags: list[str] = []
    for t in (playbook.get("best_hashtags") or []) + sugg:
        t = t.lower().lstrip("#")
        if t and t not in SPAM_TAGS and t not in merged_tags:
            merged_tags.append(t)

    result.pop("candidates", None)
    data.update({
        "updated_at": now.isoformat(timespec="seconds"),
        "queried": queried,
        "top": result["top"],
        "seen_reel_ids": seen_map,
        "fresh_qualified_count": result.get("fresh_qualified_count", len(result["top"])),
        "unseen_remaining": result.get("unseen_remaining", 0),
        "top_hooks": result["top_hooks"],
        "trending_hashtags": result["trending_hashtags"],
        "discovered_hashtags": result["discovered_hashtags"] or data.get("discovered_hashtags", []),
        "best_hours": result["best_hours"],
        "suggested_hashtags": merged_tags[:25],
        "ai_playbook": playbook,
    })
    cutoff = now - timedelta(days=8)
    data["hashtag_log"] = {t: ts for t, ts in log_.items() if datetime.fromisoformat(ts) >= cutoff}

    report = format_report(
        result, queried + ["@" + u for u in scanned], merged_tags,
        now.astimezone(ZoneInfo(cfg.timezone)), playbook=playbook, max_age_days=max_age_days,
    )
    if notes:
        report += "\n\n" + "\n".join("ℹ️ " + n for n in notes)
    if errors:
        report += "\n\n⚠️ " + esc("; ".join(errors)[:800])
    tg.send_message(cfg.telegram_user_id, report)
    log.info("trend radar v3: %d total reels scanned, %d fresh qualified, %d accounts, %d errors",
             len(items), result.get("fresh_qualified_count", 0), len(scanned), len(errors))
    return data


def favourites_link_count(cfg: Config) -> int | None:
    """Number of reel links currently in the Drive favourites file (None if it can't be read)."""
    name = (cfg.trends.get("drive_links_file") or "").strip()
    file_id = os.environ.get("LINKS_FILE_ID", "").strip()
    if not (name or file_id) or not cfg.google_sa_info:
        return None
    try:
        from .drive import DriveClient
        drive = DriveClient(cfg.google_sa_info)
        file_id = file_id or drive.find_file(name)
        if not file_id:
            return None
        return sum(1 for ln in drive.read_text(file_id).splitlines() if "instagram.com/" in ln)
    except Exception as exc:  # noqa: BLE001
        log.warning("could not read favourites file: %s", exc)
        return None


def main() -> int:
    setup_logging()
    cfg = load_config()
    cfg.require("telegram_token", "telegram_user_id")
    if not cfg.trends.get("enabled", True):
        log.info("trends disabled in config.yaml")
        return 0
    data = load_trends()
    now_utc = datetime.now(timezone.utc)
    today_local = now_utc.astimezone(ZoneInfo(cfg.timezone)).date().isoformat()
    last_fav_day = (data.get("favourites") or {}).get("day")
    # Run when: forced (dashboard/manual), OR first run of a new day (daily 6 AM), OR file is empty.
    force = os.environ.get("TRENDS_FORCE", "").lower() in ("1", "true", "yes")
    if not force and last_fav_day == today_local:
        n = favourites_link_count(cfg)
        if n:
            log.info("Already ran today (%s) and Favourite Reels file still has %d link(s) – skipping Trend Radar",
                     today_local, n)
            return 0
    from .instagram import InstagramClient
    page = cfg.pages[cfg.trends.get("page", next(iter(cfg.pages)))]
    page.require("ig_id", "token")
    ig = InstagramClient(page.ig_id, page.token, cfg.graph_version, host=cfg.graph_host)
    tg = TelegramClient(cfg.telegram_token)
    data = run_trends(cfg, ig, tg, now_utc, data)
    save_trends(data)
    return 0


if __name__ == "__main__":
    sys.exit(main())
