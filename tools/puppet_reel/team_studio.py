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
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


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
    for model in ("gemini-3-flash-preview", "gemini-3.1-flash-lite-preview", "gemini-3.5-flash-lite"):
        for _ in range(2):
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
                    headers=headers, json=body, timeout=timeout,
                )
            except requests.RequestException as exc:
                last_err = f"{model} network/timeout: {exc}"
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
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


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

    hero = args.hero.strip()
    min_score = int(getattr(args, "min_score", 90))
    max_rounds = int(getattr(args, "max_rounds", 5))
    angle = (args.angle or "").strip()
    if not angle:
        for b in memory.get("backlog") or []:
            if str(b.get("hero", "")).strip().lower() == hero.lower():
                angle = str(b.get("hook_seed", ""))
                break

    writer_schema = {
        "type": "OBJECT",
        "properties": {
            "title": {"type": "STRING"},
            "hook_line": {"type": "STRING"},
            "script": {"type": "STRING"},
            "caption": {"type": "STRING"},
            "word_count": {"type": "INTEGER"},
        },
        "required": ["title", "hook_line", "script", "caption", "word_count"],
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
                "ONLY the weak lines (adopt or sharpen the Critic's suggested hook/closing while staying 115-136 words)!\n"
            )
        else:
            revision_block = ""

        writer_prompt = (
            "You are Agent 2 (Viral Hinglish Cricket Scriptwriter) for @jersey_unfolded.\n"
            f"Write ONE explosive, emotionally gripping 2D paper-cutout puppet theater Reel script about: {hero}\n"
            + (f"Core struggle / hook seed: {angle}\n" if angle else "")
            + (f"Proven channel hooks (match their violent-contrast punch, NEVER copy):\n{ref_hooks}\n" if ref_hooks else "")
            + revision_block
            + f"\nSTRICT 1-MILLION-VIEW BLUEPRINT (must pass Retention Critic >= {min_score}/100):\n"
            "1. WORD COUNT: strictly 106 to 124 words (razor-tight 37–42 seconds in Charon voice for >1.35x replay ratio!).\n"
            "2. BEAT 1 (0–2.2s VIOLENT CONTRAST HOOK): Never open with calm scenery! Open with an impossible, shocking real truth "
            "like 'Jis ladke ke Papa raat teen baje guzar gaye, woh subah nau baje batting karne utar gaya!' "
            f"STRICT MYSTERY: NEVER mention '{hero}' or any nickname anywhere in the first 78% of the script!\n"
            "3. MID-VIDEO GOOSEBUMPS SPIKE (~20s mark): Put the single rawest, most tear-jerking real sacrifice right in the middle "
            "using crisp staccato sentences with ' — ' and '!'.\n"
            f"4. DELAYED REVEAL (at ~80–85% word mark): Drop 'Naam — {hero}!' followed by 1 roaring triumph sentence.\n"
            "5. CLOSING CALLBACK PROVERB: End with 'Kehte hain, ...!' directly reusing the exact physical noun/image "
            "from Beat 1 so the 60ms loop cut snaps seamlessly back into Sentence 1!\n"
            "6. NO emojis, NO markdown, NO stage directions inside `script` (pure spoken Roman Hinglish).\n"
            "7. `caption`: Ready-to-post Instagram caption in Roman Hinglish engineered for DM SHARES + COMMENTS:\n"
            "   - Line 1 (<=100 chars, ZERO player-name spoiler): scroll-stopping curiosity hook (max 1 emoji)\n"
            "   - Line 2 (ZERO player-name spoiler): short searchable Reels SEO sentence\n"
            "   - Line 3: High-velocity IDENTITY DM-SHARE + CLUE trigger: 'Kis clue pe naam pakda? Comment karo aur apne sabse bade cricket dost ko bhejo! 🏏'\n"
            "   - Blank line + exactly 14 tiered Indian cricket hashtags (no spam like #f4f/#l4l)."
        )
        draft = _gemini_json(api_key, writer_prompt, writer_schema)
        wc = len(draft["script"].split())
        draft["word_count"] = wc
        leaked, reveal_pct = _check_name_leak(draft["script"], hero)

        critic_prompt = (
            "You are Agent 3 (Ruthless Viral Retention Critic) for @jersey_unfolded.\n"
            f"Score this script about {hero} strictly out of 100 across 5 rubrics (0-20 each):\n"
            "1. hook_score (0-20): Violent-contrast scroll-stop shock in Sentence 1 (not slow scenery)?\n"
            f"2. reveal_score (0-20): Actual first name appearance is at {int(reveal_pct * 100)}% of words "
            f"({'EARLY LEAK — penalize <=10!' if leaked else 'great timing >=70%!'}). Crisp 'Naam — ...!' reveal?\n"
            f"3. pacing_score (0-20): Actual word count is {wc} words (ideal 115-136). Crisp staccato sentences with '—' and '!'?\n"
            "4. emotion_score (0-20): Specific real struggle, family sacrifice, rock-bottom pain, and electric stadium climax?\n"
            "5. callback_score (0-20): Closing 'Kehte hain...' proverb directly echoes the exact physical noun/image of Sentence 1?\n"
            "Compute total_score = exact sum of the 5 scores.\n"
            "Also write `suggested_hook` (a 19-20/20 Roman Hinglish opening sentence) and `suggested_closing` "
            "(a 19-20/20 Roman Hinglish 'Kehte hain...' callback sentence echoing Sentence 1) so the writer can hit >=92/100 next round!\n\n"
            f"SCRIPT:\n{draft['script']}\n\nCAPTION:\n{draft['caption']}"
        )
        crit = _gemini_json(api_key, critic_prompt, critic_schema)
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
            f"({crit.get('feedback', '')[:110]})"
        )
        if score > best_score:
            best_score = score
            best_draft = {**draft, "critic": crit, "round": rnd}
        if score >= min_score and not leaked and 100 <= wc <= 132:
            break

    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "script.txt").write_text(best_draft["script"].strip() + "\n", encoding="utf-8")
    (out_dir / "caption.txt").write_text(best_draft["caption"].strip() + "\n", encoding="utf-8")
    (out_dir / "brief.json").write_text(
        json.dumps(
            {
                "hero": hero,
                "title": best_draft["title"],
                "hook_line": best_draft["hook_line"],
                "word_count": best_draft["word_count"],
                "score": best_score,
                "critic": best_draft["critic"],
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"SAVED SCRIPT ({best_score}/100, {best_draft['word_count']}w) -> {out_dir}")
    return 0


def cmd_build_anim_spec(args) -> int:
    """Agent 4B (Puppet Animation & Caricature Likeness Director):
    Reads `<work_dir>/timeline.json` and writes `<work_dir>/anim_spec.json` with:
      - Unmistakable stylized 2D paper-cutout caricature facial likeness landmarks of `--hero`
      - 5 empty 9:16 paper-theater diorama stages (`st0`..`st4`)
      - 6 two-pose `#00FF00` chroma-green 16:9 sprite sheets (`sp0`..`sp5`) with distinct Pose A <-> Pose B movement
      - 1-to-1 `scene_bindings` mapping every scene in `timeline.json` to `{stage, sprite, swap_poses, scale}`
    """
    load_dotenv(REPO_ROOT / ".env")
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise SystemExit("GEMINI_API_KEY is not set")

    work_dir = Path(args.work_dir).resolve()
    tl_path = work_dir / "timeline.json"
    if not tl_path.exists():
        raise SystemExit(f"timeline.json not found in {work_dir}")
    tl = json.loads(tl_path.read_text(encoding="utf-8"))
    scenes = tl.get("scenes") or []
    hero = args.hero.strip()

    numbered_beats = "\n".join(
        f"{idx}: ({sc.get('dur', 3.0):.2f}s) [{sc.get('top_strip', '')}] {sc.get('roman', '')}"
        for idx, sc in enumerate(scenes)
    )
    spec_schema = {
        "type": "OBJECT",
        "properties": {
            "likeness_desc": {"type": "STRING"},
            "stages": {
                "type": "ARRAY",
                "items": {
                    "type": "OBJECT",
                    "properties": {
                        "id": {"type": "STRING"},
                        "mood": {"type": "STRING"},
                        "desc": {"type": "STRING"},
                    },
                    "required": ["id", "mood", "desc"],
                },
            },
            "sprites": {
                "type": "ARRAY",
                "items": {
                    "type": "OBJECT",
                    "properties": {
                        "id": {"type": "STRING"},
                        "outfit_age": {"type": "STRING"},
                        "pose_a": {"type": "STRING"},
                        "pose_b": {"type": "STRING"},
                    },
                    "required": ["id", "outfit_age", "pose_a", "pose_b"],
                },
            },
            "scene_bindings": {
                "type": "ARRAY",
                "items": {
                    "type": "OBJECT",
                    "properties": {
                        "stage": {"type": "STRING"},
                        "sprite": {"type": "STRING"},
                        "swap_poses": {"type": "BOOLEAN"},
                        "scale": {"type": "NUMBER"},
                    },
                    "required": ["stage", "sprite", "swap_poses", "scale"],
                },
            },
        },
        "required": ["likeness_desc", "stages", "sprites", "scene_bindings"],
    }
    prompt = (
        f"You are the Lead 2D Paper-Marionette Animation & Caricature Likeness Director for @jersey_unfolded.\n"
        f"Design a complete multi-pose 2.5D animated puppet specification (`anim_spec.json`) for Indian cricketer: {hero}\n\n"
        f"TIMELINE SCENES ({len(scenes)} beats):\n{numbered_beats}\n\n"
        "STRICT REQUIREMENTS:\n"
        f"1. `likeness_desc` (45-70 words): Describe the UNMISTAKABLE stylized 2D paper-cutout caricature facial landmarks of {hero} "
        "(exact face shape, jawline/cheeks, signature haircut/curls/turban, eyebrows, eyes, nose bridge, exact beard/mustache/stubble silhouette, "
        "warm Indian skin tone). Explicitly end with: 'NO helmet covering the head or face so facial likeness is 100% visible!'\n"
        "2. `stages`: Exactly 5 EMPTY vertical 9:16 paper-theater stage backdrops (`st0`..`st4`) covering the story's locations "
        "(childhood/struggle room or street, training/dressing room, dramatic stadium pitch, emotional rock-bottom/turning point, "
        "grand golden victory podium). ZERO people/characters/text in any stage!\n"
        f"3. `sprites`: Exactly 6 two-pose 16:9 `#00FF00` chroma-green sprite sheets (`sp0`..`sp5`) of {hero} across the story arc "
        "(early humble youth/struggle outfits -> plain domestic kit -> plain royal-blue national jersey, zero logos/numbers/text, NO helmet!). "
        "In EVERY sprite, `pose_a` (Left half) and `pose_b` (Right half) MUST have DRAMATICALLY DIFFERENT arm, prop, head, and facial-expression "
        "positions so switching `Pose A <-> Pose B` produces vivid stop-motion puppet acting! Describe pure physical postures & gestures only "
        "(e.g. 'hands folded in namaste', 'pointing both index fingers up to the sky', 'wiping cheek with forearm') — NEVER put death/funeral/medical words in sprite prompts!\n"
        f"4. `scene_bindings`: Exactly {len(scenes)} items (one per timeline beat 0..{len(scenes)-1}) referencing valid `stage` IDs (`st0`..`st4`) "
        "and `sprite` IDs (`sp0`..`sp5`), setting `swap_poses` (`true`/`false`) to vary starting pose across consecutive beats, and `scale` (`0.98`..`1.06`)."
    )
    raw = _gemini_json(api_key, prompt, spec_schema, timeout=70)
    stage_ids = {s["id"] for s in raw["stages"]}
    sprite_ids = {s["id"] for s in raw["sprites"]}
    def_stage = raw["stages"][0]["id"]
    def_sprite = raw["sprites"][0]["id"]

    bindings = list(raw.get("scene_bindings") or [])
    while len(bindings) < len(scenes):
        bindings.append(dict(bindings[-1]) if bindings else {"stage": def_stage, "sprite": def_sprite, "swap_poses": False, "scale": 1.0})
    bindings = bindings[: len(scenes)]
    for b in bindings:
        if b.get("stage") not in stage_ids:
            b["stage"] = def_stage
        if b.get("sprite") not in sprite_ids:
            b["sprite"] = def_sprite
        b["scale"] = round(max(0.92, min(1.10, float(b.get("scale", 1.0)))), 3)

    anim_spec = {
        "cricketer_name": hero,
        "likeness_desc": raw["likeness_desc"],
        "anchor_sprite": (args.anchor_sprite or "").strip(),
        "stages": raw["stages"],
        "sprites": raw["sprites"],
        "scene_bindings": bindings,
    }
    out_p = work_dir / "anim_spec.json"
    out_p.write_text(json.dumps(anim_spec, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"SAVED ANIM_SPEC ({len(raw['stages'])} stages, {len(raw['sprites'])} 2-pose sprites, {len(bindings)} bindings) -> {out_p}")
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
    if not (34.0 <= meta["duration_s"] <= 58.0):
        errs.append(f"duration {meta['duration_s']}s out of 34-58s range")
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

    p_ws = sub.add_parser("write-script", help="Agent 2 & 3 (Scriptwriter + Critic): generate & score script + caption")
    p_ws.add_argument("--hero", required=True)
    p_ws.add_argument("--angle", default="")
    p_ws.add_argument("--out", required=True)
    p_ws.add_argument("--min-score", type=int, default=90)
    p_ws.add_argument("--max-rounds", type=int, default=5)
    p_ws.set_defaults(fn=cmd_write_script)

    p_as = sub.add_parser("build-anim-spec", help="Agent 4B (Animation & Likeness Director): build multi-pose anim_spec.json")
    p_as.add_argument("--hero", required=True)
    p_as.add_argument("--work-dir", required=True)
    p_as.add_argument("--anchor-sprite", default="")
    p_as.set_defaults(fn=cmd_build_anim_spec)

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
