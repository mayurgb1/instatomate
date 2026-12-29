"""Multi-Agent Editorial & Production Studio CLI for @jersey_unfolded (page2).

Coordinates the 5-agent workflow:
  1. Growth Analyst (`status`)         -> reads growth.json + channel_memory.json, calculates buffer deficit
  2. Scriptwriter (`write-script`)     -> writes viral Hinglish delayed-reveal script + caption
  3. Retention Critic (`write-script`) -> scores 0-100 across 5 rubrics, rewrites up to 3x until >= 88
  4. Voice & Puppet Art                -> plan_and_voice.py + gen_grids_wf.py (called by orchestrator)
  5. QA & Publisher (`qa-and-record`)  -> ffprobe validation, standardized naming, memory update

Usage:
    python tools/puppet_reel/team_studio.py status [--queue-count 2]
    python tools/puppet_reel/team_studio.py write-script --hero "MS Dhoni" --out tools/puppet_reel/out_ep03
    python tools/puppet_reel/team_studio.py qa-and-record --mp4 ... --caption ... --hero "MS Dhoni" --episode 3 --hook "..." --out-dir ...
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import requests
from dotenv import load_dotenv

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
MEMORY_PATH = HERE / "channel_memory.json"
GROWTH_PATH = REPO_ROOT / "growth.json"
SKILL_PATH = REPO_ROOT / ".agents" / "skills" / "jersey-reel" / "SKILL.md"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def load_jersey_reel_skill() -> str:
    """Load the canonical `jersey-reel` SKILL.md instructions so every script follows them verbatim."""
    if SKILL_PATH.exists():
        return SKILL_PATH.read_text(encoding="utf-8").strip()
    global_fallback = Path.home() / ".gemini" / "config" / "skills" / "jersey-reel" / "SKILL.md"
    if global_fallback.exists():
        return global_fallback.read_text(encoding="utf-8").strip()
    raise FileNotFoundError(f"Required jersey-reel skill not found at {SKILL_PATH}")


def _verify_hero_facts_web(hero: str, angle: str = "") -> str:
    """Verify real dates, numbers, places, scores, and family details via web search + Wikipedia
    before writing any script (enforces `## Before writing` in jersey-reel SKILL.md)."""
    load_dotenv(REPO_ROOT / ".env")
    serper_key = os.environ.get("SERPER_API_KEY", "").strip()
    tavily_key = os.environ.get("TAVILY_API_KEY", "").strip()
    snippets: list[str] = []
    q = f"{hero} Indian cricketer early life family struggle origin story {angle[:80]}".strip()

    try:
        if serper_key:
            r = requests.post(
                "https://google.serper.dev/search",
                headers={"X-API-KEY": serper_key, "Content-Type": "application/json"},
                json={"q": q, "gl": "in", "num": 6},
                timeout=12,
            )
            if r.status_code == 200:
                data = r.json()
                kg = data.get("knowledgeGraph") or {}
                if kg.get("description"):
                    snippets.append(f"[KnowledgeGraph] {kg['description']}")
                for item in (data.get("organic") or [])[:5]:
                    snippets.append(f"- {item.get('title', '')}: {item.get('snippet', '')}")
        elif tavily_key:
            r = requests.post(
                "https://api.tavily.com/search",
                json={"api_key": tavily_key, "query": q, "max_results": 5},
                timeout=12,
            )
            if r.status_code == 200:
                for item in (r.json().get("results") or [])[:5]:
                    snippets.append(f"- {item.get('title', '')}: {str(item.get('content', ''))[:240]}")
    except Exception:  # noqa: BLE001
        pass

    # Always supplement with Wikipedia REST summary ($0, zero hallucinations on basic bio facts)
    slug = hero.strip().replace(" ", "_")
    hdr = {"User-Agent": "InstatomateStudio/1.0"}
    for cand in (slug, f"{slug}_(cricketer)"):
        try:
            wr = requests.get(f"https://en.wikipedia.org/api/rest_v1/page/summary/{cand}", headers=hdr, timeout=10)
            if wr.status_code == 200 and wr.json().get("extract"):
                snippets.insert(0, f"[Wikipedia] {wr.json()['extract'][:600]}")
                break
        except Exception:  # noqa: BLE001
            continue

    return "\n".join(snippets[:6]).strip()


def _load_json(path: Path, default: dict) -> dict:
    if not path.exists():
        return dict(default)
    txt = path.read_text(encoding="utf-8").strip()
    return json.loads(txt) if txt else dict(default)


def _save_json(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _safe_slug(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", name.strip()).strip("_") or "Hero"


def _detect_live_trending_cricketers(candidates: list[str]) -> list[str]:
    """Use free SERPER_API_KEY or TAVILY_API_KEY (if present) to detect which backlog heroes
    are trending in Indian cricket news THIS WEEK so we hijack live national search traffic."""
    if not candidates:
        return []
    load_dotenv(REPO_ROOT / ".env")
    serper_key = os.environ.get("SERPER_API_KEY", "").strip()
    tavily_key = os.environ.get("TAVILY_API_KEY", "").strip()
    blob = ""
    try:
        if serper_key:
            r = requests.post(
                "https://google.serper.dev/news",
                headers={"X-API-KEY": serper_key, "Content-Type": "application/json"},
                json={"q": "Indian cricket trending player hero innings news", "gl": "in", "tbs": "qdr:w", "num": 15},
                timeout=10,
            )
            if r.status_code == 200:
                blob = " ".join(
                    f"{n.get('title', '')} {n.get('snippet', '')}" for n in (r.json().get("news") or [])
                ).lower()
        elif tavily_key:
            r = requests.post(
                "https://api.tavily.com/search",
                json={"api_key": tavily_key, "query": "trending Indian cricket player hero news this week", "days": 7, "max_results": 10},
                timeout=10,
            )
            if r.status_code == 200:
                blob = " ".join(
                    f"{n.get('title', '')} {n.get('content', '')}" for n in (r.json().get("results") or [])
                ).lower()
    except Exception:  # noqa: BLE001
        return []
    if not blob:
        return []
    common_surnames = {"singh", "sharma", "kumar", "verma", "varma", "patel", "yadav", "khan", "reddy"}
    hits = []
    for hero in candidates:
        parts = [p.lower() for p in hero.strip().split() if len(p) >= 3]
        full = " ".join(parts)
        if full and full in blob:
            hits.append(hero)
            continue
        distinctive = parts[-1] if (parts and parts[-1] not in common_surnames and len(parts[-1]) >= 5) else (parts[0] if parts and len(parts[0]) >= 5 else "")
        if distinctive and re.search(rf"\b{re.escape(distinctive)}\b", blob):
            hits.append(hero)
    return hits


def compute_buffer_plan(memory: dict, queue_count: int, *, check_live_trends: bool = False) -> dict:
    target = int(memory.get("target_queue_buffer", 6))
    max_batch = int(memory.get("max_reels_per_batch", 2))
    deficit = max(0, target - max(0, int(queue_count)))
    needed = min(max_batch, deficit)

    produced_heroes = {str(p.get("hero", "")).strip().lower() for p in memory.get("produced") or []}
    backlog = sorted(memory.get("backlog") or [], key=lambda x: int(x.get("priority", 999)))
    available = [b for b in backlog if str(b.get("hero", "")).strip().lower() not in produced_heroes]

    trending_hits: list[str] = []
    if check_live_trends and available:
        trending_hits = _detect_live_trending_cricketers([str(b.get("hero", "")) for b in available])
        if trending_hits:
            hit_set = {h.lower() for h in trending_hits}
            available = (
                [b for b in available if str(b.get("hero", "")).lower() in hit_set]
                + [b for b in available if str(b.get("hero", "")).lower() not in hit_set]
            )

    return {
        "queue_count": int(queue_count),
        "target_queue_buffer": target,
        "deficit": deficit,
        "needed_now": needed,
        "next_episode_number": int(memory.get("next_episode_number", len(produced_heroes) + 1)),
        "live_trending_matches": trending_hits,
        "recommended": available[:needed],
        "remaining_backlog_count": len(available),
    }


def _sync_growth_into_memory(memory: dict, growth: dict) -> None:
    p2 = (growth.get("pages") or {}).get(memory.get("page_key", "page2")) or {}
    recent = p2.get("recent_reels") or []
    if not recent:
        return
    for prod in memory.get("produced") or []:
        hook_words = set(re.findall(r"[a-z0-9]+", str(prod.get("hook", "")).lower()))
        for r in recent:
            r_words = set(re.findall(r"[a-z0-9]+", str(r.get("hook", "")).lower()))
            if hook_words and r_words and len(hook_words & r_words) >= 3:
                prod["views"] = int(r.get("views") or 0)
                prod["replay_x"] = float(r.get("replay_x") or 0.0)
                prod["shares"] = int(r.get("shares") or 0)
                prod["saves"] = int(r.get("saves") or 0)
                break


def _gemini_json(api_key: str, prompt: str, schema: dict, timeout: int = 55) -> dict:
    headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
    last_err = ""
    models = (
        "gemini-3-flash-preview",
        "gemini-4-helium",
        "gemini-4-hydrogen",
        "gemini-3.1-flash-lite-preview",
        "gemini-3.5-flash-lite",
    )
    for model in models:
        is_g4 = model.startswith("gemini-4-")
        attempts = 1 if is_g4 else 2
        req_timeout = 15 if is_g4 else timeout
        for _ in range(attempts):
            body = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {
                    "maxOutputTokens": 4096,
                    "responseMimeType": "application/json",
                    "responseSchema": schema,
                },
            }
            if "3-flash" in model:
                body["generationConfig"]["thinkingConfig"] = {"thinkingBudget": 512}
            try:
                r = requests.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                    headers=headers, json=body, timeout=req_timeout,
                )
            except requests.RequestException as exc:
                last_err = f"{model} network/timeout: {exc}"
                if not is_g4:
                    time.sleep(2)
                continue
            if r.status_code == 200:
                cands = r.json().get("candidates") or [{}]
                tparts = cands[0].get("content", {}).get("parts") or []
                txt = "\n".join(p["text"] for p in tparts if "text" in p and not p.get("thought")).strip()
                m = re.search(r"\{.*\}", txt, re.DOTALL)
                if m:
                    return json.loads(m.group(0), strict=False)
            last_err = f"{model} HTTP {r.status_code}: {r.text[:200]}"
            if r.status_code in (429, 503):
                if not is_g4:
                    time.sleep(2)
                continue
            break
    raise RuntimeError(f"Gemini call failed: {last_err}")


def cmd_status(args) -> int:
    memory = _load_json(MEMORY_PATH, {})
    growth = _load_json(GROWTH_PATH, {"pages": {}})
    _sync_growth_into_memory(memory, growth)
    _save_json(MEMORY_PATH, memory)

    p2 = (growth.get("pages") or {}).get(memory.get("page_key", "page2")) or {}
    q_count = args.queue_count if args.queue_count is not None else int(p2.get("queue_remaining", 0))
    plan = compute_buffer_plan(memory, q_count, check_live_trends=True)
    out = {
        "channel": memory.get("channel", "@jersey_unfolded"),
        "drive_folder_id": memory.get("drive_folder_id", ""),
        "voice": memory.get("voice", "Charon"),
        "followers": int(p2.get("followers_count") or 0),
        "avg_replay_x": float(p2.get("avg_replay_x") or 0.0),
        "top_hooks": (p2.get("top_hooks") or [])[:3],
        **plan,
    }
    bp_path = REPO_ROOT / "viral_blueprint.json"
    if bp_path.exists():
        bp = _load_json(bp_path, {})
        unprod = [r for r in (bp.get("top_opportunities") or []) if not r.get("already_produced")][:3]
        out["live_intel_updated_at"] = bp.get("generated_at", "")
        out["live_intel_top_3"] = [
            {"hero": r["hero"], "viral_score": r["viral_score"], "why_now": r["why_now"]}
            for r in unprod
        ]
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


def cmd_intel(args) -> int:
    from src.growth_intel import run_full_growth_intel

    bp = run_full_growth_intel(sync_memory=not args.no_memory_sync, send_telegram=args.telegram)
    top5 = [r for r in (bp.get("top_opportunities") or []) if not r.get("already_produced")][:5]
    print(json.dumps({
        "generated_at": bp.get("generated_at"),
        "scrape_summary": bp.get("scrape_summary"),
        "own_bottlenecks": (bp.get("own_channel_autopsy") or {}).get("bottlenecks", []),
        "winning_sub_niche": (bp.get("competitor_autopsy") or {}).get("winning_sub_niche", ""),
        "top_5_unproduced": [
            {"hero": r["hero"], "viral_score": r["viral_score"], "why_now": r["why_now"]}
            for r in top5
        ],
    }, indent=2, ensure_ascii=False))
    return 0


_NOISY_HASHTAGS = {
    "#viralreels", "#explorepage", "#trendingreels", "#reels", "#fyp", "#viral",
    "#f4f", "#l4l", "#followforfollow", "#likeforlike", "#cricketreels",
    "#cricketlovers", "#motivation", "#inspiration", "#cricketfacts", "#cricketlife",
}


def sanitize_shreyes_hashtags(caption: str, hero: str, max_tags: int = 5) -> str:
    """Enforce @shreyesbagall's 4-5 laser hashtag rule while stripping noisy generic discovery spam."""
    lines = [ln.rstrip() for ln in (caption or "").strip().splitlines()]
    raw_tags: list[str] = []
    body_lines: list[str] = []
    for ln in lines:
        found = re.findall(r"#[A-Za-z0-9_]+", ln)
        if found and not re.sub(r"#[A-Za-z0-9_]+", "", ln).strip():
            raw_tags.extend(found)
        else:
            body_lines.append(ln)
    if not raw_tags:
        raw_tags = re.findall(r"#[A-Za-z0-9_]+", caption or "")
        body_lines = [re.sub(r"\s*#[A-Za-z0-9_]+", "", ln).rstrip() for ln in body_lines]

    clean_tags: list[str] = []
    seen_low: set[str] = set()
    hero_tag = "#" + re.sub(r"[^A-Za-z0-9]+", "", hero or "")
    for t in [hero_tag] + raw_tags + ["#TeamIndia", "#CricketStory", "#OriginStory"]:
        if len(t) <= 1:
            continue
        low = t.lower()
        if low in _NOISY_HASHTAGS or low in seen_low:
            continue
        seen_low.add(low)
        clean_tags.append(t)
        if len(clean_tags) >= max_tags:
            break

    while body_lines and not body_lines[-1].strip():
        body_lines.pop()
    body = "\n".join(body_lines).strip()
    return f"{body}\n\n{' '.join(clean_tags)}".strip()


_BANNED_VAGUE_OPENERS = (
    "raat teen baje phone",
    "raat ke teen baje phone",
    "sab khatam ho gaya",
    "ek aisa ladka",
    "kismat ko kuch aur",
    "sapne bahut bade the",
)

_CONCRETE_HOOK_NOUNS = {
    "over", "gend", "ball", "bat", "chhakka", "chhakke", "chauka", "run", "wicket",
    "stumps", "pitch", "maidan", "jersey", "cricket", "cricketer", "match", "world",
    "cup", "test", "team", "bowler", "batting", "keeper", "gloves", "pads", "academy",
    "coach", "trial", "selector", "chain", "gehne", "sone", "fauji", "kargil",
    "dukaan", "carpenter", "lakdi", "ticket", "platform", "tiffin", "udhar", "kiraya",
    "medal", "skating", "gold", "deewar", "neend", "khoon", "bus", "train", "station",
    "cycle", "scooter", "chappal", "school",
}


def _check_hook_quality(script: str) -> tuple[bool, str]:
    """Enforce Second 0-2 Cricket + Concrete Sacrifice Hook Gate:
    First 14 words (~3.5s) MUST establish a concrete cricket or physical family-sacrifice cue
    and MUST NEVER open on vague soap-opera melodrama ('Raat teen baje phone baja — sab khatam ho gaya')."""
    words = re.findall(r"[A-Za-z0-9]+", (script or "").lower())
    opening_blob = " ".join(words[:14])
    for cliche in _BANNED_VAGUE_OPENERS:
        if cliche in opening_blob:
            return False, f"Banned vague melodrama opener ('{cliche}') with zero cricket context"
    hit_nouns = [w for w in words[:14] if w in _CONCRETE_HOOK_NOUNS]
    if not hit_nouns:
        return False, "Zero concrete cricket or tangible family-sacrifice cue in first 14 words (~3.5s)"
    return True, f"Concrete Second 0-2 cue ({hit_nouns[0]})"


def _check_name_leak(script: str, hero: str) -> tuple[bool, float]:
    """Return (leaked_early, first_pct). True if any hero name token (>=4 chars) appears before 70% word mark."""
    words = re.findall(r"[A-Za-z0-9]+", script.lower())
    if not words:
        return False, 1.0
    tokens = [t.lower() for t in re.findall(r"[A-Za-z0-9]+", hero) if len(t) >= 4]
    if not tokens:
        tokens = [hero.strip().lower()]
    first_idx = len(words)
    for i, w in enumerate(words):
        if w in tokens:
            first_idx = i
            break
    pct = first_idx / max(len(words), 1)
    return pct < 0.70, round(pct, 2)


def cmd_write_script(args) -> int:
    load_dotenv(REPO_ROOT / ".env")
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise SystemExit("GEMINI_API_KEY is not set")

    memory = _load_json(MEMORY_PATH, {})
    growth = _load_json(GROWTH_PATH, {"pages": {}})
    p2 = (growth.get("pages") or {}).get(memory.get("page_key", "page2")) or {}
    top_hooks = (p2.get("top_hooks") or [])[:3]
    produced_hooks = [p.get("hook", "") for p in (memory.get("produced") or [])[-3:] if p.get("hook")]
    brain = p2.get("growth_brain") or {}
    w_min = int(brain.get("target_words_min") or 70)
    w_max = int(brain.get("target_words_max") or 86)
    dur_lbl = str(brain.get("target_duration_s") or "23-28s")
    live_avg_wt = float(p2.get("avg_watch_time_s") or 0.0)
    live_shares = int(p2.get("shares") or 0)
    brain_note = (
        f"LIVE GROWTH BRAIN DIRECTIVE (avg_watch={live_avg_wt:.1f}s, shares={live_shares}): "
        f"Bottleneck = {brain.get('bottleneck', 'tighten retention')}. "
        f"Target strictly {w_min}-{w_max} words ({dur_lbl}) so viewers reach 75%+ watch completion!\n"
    )

    # Enforce jersey-reel SKILL.md 45-48s 3-Act Mini-Movie spec (Dhc_UnyBqo7 blueprint: 130-150w, 20-22 shots @ ~2.2s)
    skill_instructions = load_jersey_reel_skill()
    w_min, w_max, dur_lbl = 128, 152, "45-48s"

    hero = args.hero.strip()
    min_score = int(getattr(args, "min_score", 90))
    max_rounds = int(getattr(args, "max_rounds", 5))
    angle = (args.angle or "").strip()
    produced_set = {str(p.get("hero", "")).strip().lower() for p in (memory.get("produced") or [])}
    sorted_backlog = sorted(memory.get("backlog") or [], key=lambda x: int(x.get("priority", 999)))
    if not angle:
        for b in sorted_backlog:
            if str(b.get("hero", "")).strip().lower() == hero.lower():
                angle = str(b.get("hook_seed", ""))
                break
    next_hero = "agla Indian legend"
    for b in sorted_backlog:
        bh = str(b.get("hero", "")).strip()
        if bh and bh.lower() != hero.lower() and bh.lower() not in produced_set:
            next_hero = bh
            break

    verified_facts = _verify_hero_facts_web(hero, angle)
    bp_data = _load_json(REPO_ROOT / "viral_blueprint.json", {})
    intel_notes: list[str] = []
    for opp in bp_data.get("top_opportunities") or []:
        if str(opp.get("hero", "")).lower() == hero.lower():
            if opp.get("why_now"):
                intel_notes.append(f"LIVE INTERNET MOMENTUM ({opp.get('viral_score', 0)}/100): {opp['why_now']}")
            if opp.get("top_headlines"):
                intel_notes.append("RECENT LIVE HEADLINES: " + " | ".join(opp["top_headlines"][:3]))
            break
    for dline in ((bp_data.get("own_channel_autopsy") or {}).get("directives") or [])[:3]:
        intel_notes.append(f"CHANNEL DIRECTIVE: {dline}")
    intel_block = ("\nLIVE GROWTH INTELLIGENCE BRIEF:\n" + "\n".join(f"- {n}" for n in intel_notes) + "\n") if intel_notes else ""
    facts_block = (
        f"\nVERIFIED WEB & BIOGRAPHY FACTS FOR {hero.upper()} (ONLY use real facts supported here; NEVER invent hardship, dates, scores, or quotes! If the requested angle conflicts with real facts, adjust strictly to the true verified story):\n{verified_facts}\n"
        + intel_block
        if verified_facts
        else f"\nFACT-CHECK RULE: {hero} is a real cricketer — use ONLY 100% historically verified dates, numbers, places, and family details. NEVER invent hardship or quotes!\n"
        + intel_block
    )

    writer_schema = {
        "type": "OBJECT",
        "properties": {
            "title": {"type": "STRING"},
            "hook_line": {"type": "STRING"},
            "script": {"type": "STRING"},
            "voiceover": {"type": "STRING"},
            "top_strips": {"type": "ARRAY", "items": {"type": "STRING"}},
            "image_prompts": {
                "type": "OBJECT",
                "properties": {
                    "act_1_hooks_and_crossroads": {"type": "STRING"},
                    "act_2_gut_punches_and_shelf": {"type": "STRING"},
                    "act_3_twist_reveal_and_callback": {"type": "STRING"},
                },
                "required": ["act_1_hooks_and_crossroads", "act_2_gut_punches_and_shelf", "act_3_twist_reveal_and_callback"],
            },
            "caption": {"type": "STRING"},
            "first_comment": {"type": "STRING"},
            "word_count": {"type": "INTEGER"},
        },
        "required": [
            "title", "hook_line", "script", "voiceover", "top_strips",
            "image_prompts", "caption", "first_comment", "word_count",
        ],
    }
    critic_schema = {
        "type": "OBJECT",
        "properties": {
            "total_score": {"type": "INTEGER"},
            "hook_score": {"type": "INTEGER"},
            "reveal_score": {"type": "INTEGER"},
            "pacing_score": {"type": "INTEGER"},
            "emotion_score": {"type": "INTEGER"},
            "callback_score": {"type": "INTEGER"},
            "feedback": {"type": "STRING"},
            "suggested_hook": {"type": "STRING"},
            "suggested_closing": {"type": "STRING"},
        },
        "required": [
            "total_score", "hook_score", "reveal_score", "pacing_score",
            "emotion_score", "callback_score", "feedback",
            "suggested_hook", "suggested_closing",
        ],
    }

    best_draft = None
    best_score = -1

    for rnd in range(1, max_rounds + 1):
        ref_hooks = "\n".join(f"- {h}" for h in (top_hooks or produced_hooks))
        if best_draft is not None:
            c = best_draft["critic"]
            revision_block = (
                f"\n=== CURRENT BEST DRAFT (Scored {best_score}/100 — UPGRADE THIS, DO NOT START OVER!) ===\n"
                f"CURRENT SCRIPT ({best_draft['word_count']} words):\n{best_draft['script']}\n\n"
                f"CURRENT CAPTION:\n{best_draft['caption']}\n\n"
                f"RUBRIC SCORES: hook={c['hook_score']}/20, reveal={c['reveal_score']}/20, "
                f"pacing={c['pacing_score']}/20, emotion={c['emotion_score']}/20, callback={c['callback_score']}/20\n"
                f"CRITIC DIAGNOSIS: {c['feedback']}\n"
                f"CRITIC SUGGESTED OPENING HOOK: {c.get('suggested_hook', '')}\n"
                f"CRITIC SUGGESTED CLOSING CALLBACK: {c.get('suggested_closing', '')}\n"
                "INSTRUCTION: Keep every strong middle beat that already scored 18-20/20, and surgically upgrade "
                f"ONLY the weak lines (adopt or sharpen the Critic's suggested hook/closing while staying strictly {w_min}-{w_max} words)!\n"
            )
        else:
            revision_block = ""

        writer_prompt = (
            "Follow this official `jersey-reel` SKILL specification strictly and verbatim without deviating from ANY rule:\n\n"
            f"=== OFFICIAL SKILL (`jersey-reel`) ===\n{skill_instructions}\n=== END SKILL ===\n\n"
            "INPUTS FOR THIS PACKAGE:\n"
            f"- CRICKETER: {hero}\n"
            f"- UNTOLD ANGLE: {angle or 'Real verified early family/personal sacrifice to iconic Team India triumph'}\n"
            f"- NEXT EPISODE HERO: {next_hero}\n"
            + facts_block
            + (f"\nChannel benchmark hooks (match their raw human simplicity, NEVER copy):\n{ref_hooks}\n" if ref_hooks else "")
            + revision_block
            + "\nADDITIONAL STRICT CHECKS BEFORE RETURNING JSON:\n"
            f"- `script`: Count words carefully — MUST be strictly {w_min} to {w_max} words (45-48s 3-Act mini-movie, ~20-22 crisp lines @ ~2.2s/shot)! 1 sentence = 1 visual shot. NEVER write a bullet summary or dry Wikipedia scoreboard list! ACT 1 (0-13s): quirky/non-cliché 0-2s hook (playful habit, wrong dream, or physical object) -> contradiction -> prophecy -> crossroads split at ~11-13s. ACT 2 (13-35s): 3 spaced gut-punches (~14s tangible sacrifice object + double family-sacrifice stack, ~18s loss/setback, rapid ~2s milestone escalation, ~32-34s false tragic ending). ACT 3 (35-46s): miracle twist (~35-38s) -> hide name/nickname/jersey number until 80-87%, then 'Naam — {hero}!' (cross-generational gratitude/honor peak) -> poetic opening-object callback echoing line 1. ZERO like/share/follow/bhejo begging inside audio!\n"
            "- `voiceover`: Exact same lines in clean Devanagari ONLY — ZERO `[acting tags]` and ZERO English words/instructions.\n"
            "- `top_strips`: 20-22 strings, UPPERCASE, ULTRA-FAST 1-3 word glance anchors (<=22 chars ideal, <=32 hard cap, e.g. 'DANCE?', 'HAAR', '2025', 'TAAL'), NO name before reveal, ZERO 'BHEJO'/'SAVE'/'FOLLOW' begging inside the video! Leave the final strip as a clean poetic anchor (or empty string '').\n"
            "- `image_prompts`: Plan 20-22 literal visual metaphors (~2.2s each) including split-screen crossroads (11-13s), memorial object + flickering diya in rain (17-19s), empty trophy shelf with dashed '?' (33-35s), golden marquee arch reveal (80-87%), and night-to-sunrise poetic callback. Embed the full mandatory style block from Section 4 of the skill and omit celebrity proper names!\n"
            f"- `caption`: Two short human lines (no SEO filler, max 1 emoji), blank line + 'Yeh us [dost/papa/maa/behen/beti] ko bhejo jo... ❤️' (DM-share CTA lives strictly in caption, never inside the video!) + 'Kal {next_hero} ki asli kahani — follow kar lo 👇', blank line + EXACTLY 4-5 laser hashtags.\n"
            "- `first_comment`: One personal question about the viewer's own parents, friends, or struggle."
        )
        draft = _gemini_json(api_key, writer_prompt, writer_schema)
        wc = len(draft["script"].split())
        draft["word_count"] = wc
        # Strip any accidental [tags] from Devanagari voiceover and enforce concise <=32-char uppercase top_strips (zero in-video begging!)
        draft["voiceover"] = re.sub(r"\[[^\]]*\]", "", str(draft.get("voiceover") or "")).strip()
        strips_clean = [str(s).upper().strip()[:32] for s in (draft.get("top_strips") or [])]
        if not strips_clean:
            strips_clean = [""]
        draft["top_strips"] = strips_clean[:24]
        # Enforce strictly 5 laser hashtags and strip noisy generic tags (#viralreels, #explorepage, etc.)
        draft["caption"] = sanitize_shreyes_hashtags(draft.get("caption", ""), hero, max_tags=5)
        leaked, reveal_pct = _check_name_leak(draft["script"], hero)
        hook_ok, hook_reason = _check_hook_quality(draft["script"])
        tag_count = len(re.findall(r"#[A-Za-z0-9_]+", draft["caption"]))
        in_video_beg = any(re.search(r"\b(bhejo|follow|save\s*&\s*follow|like\s*karo|share\s*karo)\b", str(s), re.IGNORECASE) for s in draft["top_strips"])

        critic_prompt = (
            "You are the strict QA & Retention Critic enforcing the official `jersey-reel` 45-48s 3-Act Mini-Movie SKILL specification below:\n\n"
            f"{skill_instructions}\n"
            + facts_block
            + f"\nScore this `{hero}` package strictly out of 100 across 5 rubrics (0-20 each):\n"
            f"1. hook_score (0-20): Quirky/concrete non-cliché hook in Second 0–2 (programmatic gate: {hook_reason}) leading into contradiction + prophecy + 11s crossroads, 100% factually true? Penalize <=8 if vague melodrama or dry stats!\n"
            f"2. reveal_score (0-20): Actual first name appearance is at {int(reveal_pct * 100)}% of words "
            f"({'EARLY LEAK — penalize <=10!' if leaked else 'ideal 80-87% miracle twist reveal!'}). Exact 'Naam — {hero}!' reveal and zero pre-reveal name leak in `top_strips`?\n"
            f"3. pacing_score (0-20): Actual word count is {wc} words (target 130–150 words, 45–48s, 20–22 shots @ ~2.2s) with 3 spaced gut-punches (sacrifice -> loss -> false tragic ending) + miracle twist, clean Devanagari `voiceover` (zero [tags]/English), and ultra-fast 1-3 word `top_strips`?\n"
            f"4. emotion_score (0-20): Cross-generational gratitude/honor payoff + ZERO in-video begging (in_video_beg={in_video_beg} — penalize <=12 if 'BHEJO'/'SAVE'/'FOLLOW' appears inside top_strips!) + caption DM-share CTA ('Yeh us ... ko bhejo jo... ❤️', 'Kal {next_hero}...', 4-5 laser tags actual={tag_count}) + personal `first_comment`?\n"
            "5. callback_score (0-20): Ends with ONE poetic opening-object callback echoing line 1 directly (zero generic motivation quotes!) + literal visual metaphors (`split_crossroads`, `memorial_diya_rain`, `empty_trophy_shelf`, `marquee_reveal_arch`, `night_to_sunrise`)?\n"
            "Compute total_score = exact sum of the 5 scores.\n"
            "Also write `suggested_hook` (19-20/20 quirky/concrete true opening hook) and `suggested_closing` "
            "(19-20/20 poetic callback echoing line 1's exact object) so the writer hits >=92/100 next round!\n\n"
            f"SCRIPT ({wc} words):\n{draft['script']}\n\nVOICEOVER:\n{draft['voiceover']}\n\n"
            f"TOP STRIPS:\n{json.dumps(draft['top_strips'], ensure_ascii=False)}\n\n"
            f"CAPTION:\n{draft['caption']}\n\nFIRST COMMENT:\n{draft.get('first_comment', '')}"
        )
        crit = _gemini_json(api_key, critic_prompt, critic_schema)
        if not hook_ok and int(crit.get("hook_score", 20)) > 8:
            crit["hook_score"] = 8
            crit["feedback"] = f"[HOOK GATE FAILED: {hook_reason}] " + str(crit.get("feedback") or "")
        if in_video_beg and int(crit.get("emotion_score", 20)) > 12:
            crit["emotion_score"] = 12
            crit["feedback"] = "[IN-VIDEO BEGGING DETECTED: remove BHEJO/SAVE/FOLLOW from top_strips] " + str(crit.get("feedback") or "")
        if leaked and int(crit.get("reveal_score", 20)) > 10:
            crit["reveal_score"] = 10
        score = (
            int(crit.get("hook_score", 0))
            + int(crit.get("reveal_score", 0))
            + int(crit.get("pacing_score", 0))
            + int(crit.get("emotion_score", 0))
            + int(crit.get("callback_score", 0))
        )
        crit["total_score"] = score
        print(
            f"Round {rnd}/{max_rounds}: words={wc} reveal={int(reveal_pct*100)}% score={score}/100 "
            f"[H:{crit['hook_score']} R:{crit['reveal_score']} P:{crit['pacing_score']} E:{crit['emotion_score']} C:{crit['callback_score']}] "
            f"({crit.get('feedback', '')[:110]})",
            flush=True,
        )
        if score > best_score:
            best_score = score
            best_draft = {**draft, "critic": crit, "round": rnd}
        if score >= min_score and not leaked and hook_ok and not in_video_beg and (w_min - 6) <= wc <= (w_max + 8):
            break

    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "script.txt").write_text(best_draft["script"].strip() + "\n", encoding="utf-8")
    (out_dir / "voiceover_hi.txt").write_text(best_draft.get("voiceover", "").strip() + "\n", encoding="utf-8")
    (out_dir / "top_strips.json").write_text(
        json.dumps(best_draft.get("top_strips") or [], indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (out_dir / "image_prompts.json").write_text(
        json.dumps(best_draft.get("image_prompts") or {}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (out_dir / "caption.txt").write_text(best_draft["caption"].strip() + "\n", encoding="utf-8")
    if best_draft.get("first_comment"):
        (out_dir / "first_comment.txt").write_text(best_draft["first_comment"].strip() + "\n", encoding="utf-8")

    ip = best_draft.get("image_prompts") or {}
    strips_md = "\n".join(f"{i+1}. {s}" for i, s in enumerate(best_draft.get("top_strips") or []))
    pkg_md = (
        f"### 1. SCRIPT (Roman Hinglish)\n{best_draft['script'].strip()}\n\n"
        f"### 2. VOICEOVER\n{best_draft.get('voiceover', '').strip()}\n\n"
        f"### 3. TOP STRIPS\n{strips_md}\n\n"
        f"### 4. IMAGE PROMPTS\n"
        f"**Act 1 — Hooks & Crossroads (0–13s):**\n{ip.get('act_1_hooks_and_crossroads', ip.get('grid_1_scenes_1_to_4', ''))}\n\n"
        f"**Act 2 — Gut-Punches & Empty Shelf (13–35s):**\n{ip.get('act_2_gut_punches_and_shelf', ip.get('grid_2_scenes_5_to_8', ''))}\n\n"
        f"**Act 3 — Miracle Twist, Reveal & Callback (35–46s):**\n{ip.get('act_3_twist_reveal_and_callback', ip.get('reveal_scene_9', ''))}\n\n"
        f"### 5. CAPTION\n{best_draft['caption'].strip()}\n\n"
        f"### 6. FIRST COMMENT\n{best_draft.get('first_comment', '').strip()}\n"
    )
    (out_dir / "jersey_reel_package.md").write_text(pkg_md, encoding="utf-8")

    from src.growth_intel import score_reel_prepublish

    gate = score_reel_prepublish(
        hero=hero,
        script=best_draft["script"],
        top_strips=best_draft.get("top_strips") or [],
        caption=best_draft["caption"],
        first_comment=best_draft.get("first_comment", ""),
        blueprint=bp_data or None,
    )
    (out_dir / "brief.json").write_text(
        json.dumps(
            {
                "skill": "jersey-reel",
                "hero": hero,
                "next_hero": next_hero,
                "title": best_draft["title"],
                "hook_line": best_draft["hook_line"],
                "top_strips": best_draft.get("top_strips") or [],
                "first_comment": best_draft.get("first_comment", ""),
                "word_count": best_draft["word_count"],
                "score": best_score,
                "critic": best_draft["critic"],
                "viral_gate": gate,
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"SAVED SCRIPT ({best_score}/100, gate={gate['score']}/100 {gate['verdict']}, {best_draft['word_count']}w) -> {out_dir}")
    return 0


def probe_video(mp4_path: Path) -> dict:
    cmd = [
        "ffprobe", "-v", "error", "-print_format", "json",
        "-show_streams", "-show_format", str(mp4_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    info = json.loads(res.stdout)
    v = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), None)
    a = next((s for s in info.get("streams", []) if s.get("codec_type") == "audio"), None)
    if not v or not a:
        raise RuntimeError("Missing video or audio stream")
    dur = float(info.get("format", {}).get("duration", 0.0))
    return {
        "width": int(v.get("width", 0)),
        "height": int(v.get("height", 0)),
        "vcodec": v.get("codec_name", ""),
        "acodec": a.get("codec_name", ""),
        "duration_s": round(dur, 2),
        "size_bytes": mp4_path.stat().st_size,
    }


def cmd_qa_and_record(args) -> int:
    mp4 = Path(args.mp4).resolve()
    cap = Path(args.caption).resolve()
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    meta = probe_video(mp4)
    errs = []
    if (meta["width"], meta["height"]) != (1080, 1920):
        errs.append(f"expected 1080x1920, got {meta['width']}x{meta['height']}")
    if meta["vcodec"] not in ("h264", "hevc"):
        errs.append(f"unexpected video codec {meta['vcodec']}")
    if meta["acodec"] != "aac":
        errs.append(f"unexpected audio codec {meta['acodec']}")
    if not (20.0 <= meta["duration_s"] <= 58.0):
        errs.append(f"duration {meta['duration_s']}s out of 20-58s range")
    if meta["size_bytes"] < 500_000:
        errs.append(f"file too small ({meta['size_bytes']} bytes)")
    if errs:
        raise SystemExit("QA FAILED: " + "; ".join(errs))

    stem = f"Jersey_Unfolded_{int(args.episode):02d}_{_safe_slug(args.hero)}"
    dst_mp4 = out_dir / f"{stem}.mp4"
    dst_txt = out_dir / f"{stem}.txt"
    shutil.copy2(mp4, dst_mp4)
    if cap.exists():
        shutil.copy2(cap, dst_txt)

    memory = _load_json(MEMORY_PATH, {})
    memory.setdefault("produced", []).append(
        {
            "episode": int(args.episode),
            "hero": args.hero.strip(),
            "filename": dst_mp4.name,
            "hook": args.hook.strip(),
            "produced_at": datetime.now().date().isoformat(),
            "duration_s": meta["duration_s"],
            "views": 0,
            "replay_x": 0.0,
            "shares": 0,
            "saves": 0,
        }
    )
    memory["backlog"] = [
        b for b in (memory.get("backlog") or [])
        if str(b.get("hero", "")).strip().lower() != args.hero.strip().lower()
    ]
    memory["next_episode_number"] = max(int(memory.get("next_episode_number", 1)), int(args.episode) + 1)
    _save_json(MEMORY_PATH, memory)

    result = {
        "status": "QA_PASSED",
        "stem": stem,
        "mp4_path": str(dst_mp4),
        "caption_path": str(dst_txt) if dst_txt.exists() else "",
        "meta": meta,
        "drive_folder_id": memory.get("drive_folder_id", "1PZZG-gBa0lS_3FwnY2SigK1B1LYoF10F"),
    }
    print(json.dumps(result, indent=2))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Multi-Agent Studio CLI for @jersey_unfolded")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_st = sub.add_parser("status", help="Agent 1 (Growth Analyst): buffer status & next recommended heroes")
    p_st.add_argument("--queue-count", type=int, default=None, help="Live unposted reel count from Drive")
    p_st.set_defaults(fn=cmd_status)

    p_in = sub.add_parser("intel", help="Active Internet Growth Intelligence: scrape news, Wiki surge, competitors & own audit")
    p_in.add_argument("--telegram", action="store_true", help="Send daily Viral Growth Brief to Telegram")
    p_in.add_argument("--no-memory-sync", action="store_true", help="Do not update channel_memory.json")
    p_in.set_defaults(fn=cmd_intel)

    p_ws = sub.add_parser("write-script", help="Agent 2 & 3 (Scriptwriter + Critic): generate & score script + caption")
    p_ws.add_argument("--hero", required=True)
    p_ws.add_argument("--angle", default="")
    p_ws.add_argument("--out", required=True)
    p_ws.add_argument("--min-score", type=int, default=90)
    p_ws.add_argument("--max-rounds", type=int, default=5)
    p_ws.set_defaults(fn=cmd_write_script)

    p_qa = sub.add_parser("qa-and-record", help="Agent 5 (QA): probe MP4, copy standard filenames, update memory")
    p_qa.add_argument("--mp4", required=True)
    p_qa.add_argument("--caption", default="")
    p_qa.add_argument("--hero", required=True)
    p_qa.add_argument("--episode", type=int, required=True)
    p_qa.add_argument("--hook", default="")
    p_qa.add_argument("--out-dir", required=True)
    p_qa.set_defaults(fn=cmd_qa_and_record)

    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
