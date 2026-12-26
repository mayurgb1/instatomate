"""Step 1 (~15-25s): Parse ANY pasted script into a 16-panel (4x 2x2 grid) storyboard + synthesize & auto-align TTS voiceover.

Portable version: resolves repo root & `.env` automatically and reads page defaults (`voice`, `niche`) from config.yaml.

Usage:
    python tools/puppet_reel/plan_and_voice.py --script path/to/script.txt [--page page2] [--voice Charon] [--work-dir tools/puppet_reel/out]
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import subprocess
import sys
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import requests
from dotenv import load_dotenv

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _load_env_and_page(page_key: str, voice_override: str) -> tuple[str, str, str]:
    load_dotenv(REPO_ROOT / ".env")
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise SystemExit("GEMINI_API_KEY is not set in environment or .env")
    voice = voice_override.strip()
    niche = ""
    cfg_path = REPO_ROOT / "config.yaml"
    if page_key and cfg_path.exists():
        from src.config import load_config
        cfg = load_config(str(cfg_path))
        pc = cfg.pages.get(page_key)
        if pc is not None:
            voice = voice or pc.voice or "Charon"
            niche = pc.niche
    return api_key, voice or "Charon", niche


def gemini_json(headers: dict, prompt: str, schema: dict, audio_b64: str | None = None, timeout: int = 45) -> dict:
    parts = []
    if audio_b64:
        parts.append({"inlineData": {"mimeType": "audio/wav", "data": audio_b64}})
    parts.append({"text": prompt})

    last_err = ""
    for model in ("gemini-3-flash-preview", "gemini-4-helium", "gemini-3.1-flash-lite-preview", "gemini-3.5-flash-lite"):
        is_g4 = model.startswith("gemini-4-")
        attempts = 1 if is_g4 else 2
        req_timeout = 15 if is_g4 else max(timeout, 75)
        for _ in range(attempts):
            body = {
                "contents": [{"parts": parts}],
                "generationConfig": {
                    "maxOutputTokens": 8192,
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
                last_err = f"{model} timeout/network: {exc}"
                if not is_g4:
                    time.sleep(1.5)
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
                    time.sleep(1.5)
                continue
            break
    raise RuntimeError(f"gemini_json failed: {last_err}")


def fetch_cricketer_portrait(hero_name: str, dest_path: Path) -> Path | None:
    """Fetch a clean real reference portrait photo of the cricketer from Wikipedia's free public REST API
    so the paper-puppet caricature generator locks onto accurate real-life facial anatomy ($0, no API key)."""
    name = (hero_name or "").strip()
    if not name:
        return None
    slug = name.replace(" ", "_")
    hdr = {"User-Agent": "InstatomateStudio/1.0 (https://github.com/mayurgb1/instatomate)"}
    for candidate in (slug, f"{slug}_(cricketer)"):
        try:
            r = requests.get(
                f"https://en.wikipedia.org/api/rest_v1/page/summary/{candidate}",
                headers=hdr,
                timeout=15,
            )
            if r.status_code != 200:
                continue
            data = r.json()
            urls = [
                (data.get("thumbnail") or {}).get("source") or "",
                (data.get("originalimage") or {}).get("source") or "",
            ]
            for img_url in urls:
                if not img_url:
                    continue
                ir = requests.get(img_url, headers=hdr, timeout=25)
                if ir.status_code == 200 and len(ir.content) > 8000:
                    dest_path.parent.mkdir(parents=True, exist_ok=True)
                    dest_path.write_bytes(ir.content)
                    return dest_path
        except Exception:  # noqa: BLE001
            continue
    return None


def build_plan(headers: dict, raw_script: str, niche: str = "") -> dict:
    niche_line = f"Channel niche: {niche}\n" if niche else ""
    prompt = (
        "You are an elite director for a viral 9:16 2D paper-cutout marionette puppet theater Reel.\n"
        + niche_line +
        "Convert the user's exact script below into a fast 12-to-18 beat storyboard mapped onto distinct visual panels.\n\n"
        f"SCRIPT:\n{raw_script.strip()}\n\n"
        "STRICT RULES:\n"
        "1. Keep EVERY sentence of the user's script in exact order without dropping or rewriting their words! "
        "Split naturally into crisp punchy beats (1 short sentence per beat).\n"
        "2. `cricketer_name`: The exact full real name of the cricketer featured in this script (e.g. 'Virat Kohli', 'Rohit Sharma', 'Sachin Tendulkar').\n"
        "3. `hero_desc`: Write a STRICT HIGH-LIKENESS CARICATURE CHARACTER SHEET (55-80 words) for a flat front-facing "
        "2D watercolor cardstock marionette puppet of THIS EXACT CRICKETER — NEVER use generic 'dot eyes'! "
        "Explicitly describe: (a) the cricketer's REAL recognizable facial anatomy (exact jawline/cheeks, exact expressive eyes & "
        "signature eyebrows, exact nose bridge, exact iconic hairstyle, exact beard/mustache/stubble silhouette of the real player), "
        "(b) exact Act-1 humble youth outfit colors & Act-2/3 plain India royal-blue cricket jersey colors (zero corporate sponsor logos or text), "
        "(c) crisp cream die-cut paper outline and visible round gold brass split-pin brad rivets at shoulders, elbows, and knees.\n"
        "4. `panels`: Exactly 16 visual scene descriptions (indices 0..15). Each panel MUST describe a flat front-facing "
        "paper-cutout puppet scene with iconic theatrical poses (NO helmet grille covering the cricketer's face! NO text/letters/numbers/logos in the art!). "
        "Include ONE iconic SPLIT-SCREEN EMOTIONAL PARALLEL panel right around the climax/reveal beat (left half showing the humble struggle or parent sacrifice, "
        "right half showing the stadium triumph in a mirrored pose — like a soldier father saluting on the left and the cricketer saluting on the right!), "
        "explicitly noting early-career vs iconic adult hero reveal/climax versions, and set `mood` to:\n"
        "   - 'NIGHT' (deep purple starry night sky for tragedy/rejection/struggle)\n"
        "   - 'GOLD' (warm golden-hour yellow sky with soft paper clouds for childhood/family/hope/closure)\n"
        "   - 'STADIUM' (bright stadium floodlights & colorful blurred crowd dots for action/climax/victory).\n"
        "5. `scenes`: One item per spoken sentence:\n"
        "   - `devanagari`: Natural Hindi Devanagari script for TTS voiceover (keep crisp English nouns like 'World Cup', "
        "'hat-trick', 'pull shot' in English letters if clearer for pronunciation).\n"
        "   - `roman`: Exact Roman Hinglish sentence for the bottom karaoke badge.\n"
        "   - `acting_tag`: Short Gemini TTS bracket cue like '[curious, intriguing hook]', '[warm nostalgia]', "
        "'[sudden shock, tense]', '[hushed, heavy heartbreak]', '[fierce turning point]', '[electric excitement]', "
        "'[curious suspenseful reveal]', '[warm, clever closing punchline]'.\n"
        "   - `top_strip`: Crisp UPPERCASE Roman Hinglish documentary card (max 34 chars, separated by ' — ', NEVER leave a trailing dash, NEVER reveal the player's name before the 'Naam —' reveal!). Prefer CONCRETE place/year/score/moment stamps like 'RANCHI — FEB 2024', 'INDIA — 177/7', 'MAA KI — SONE KI CHAIN', 'PAPA KE LIYE — SALUTE' over generic hype phrases!\n"
        "   - `bubble`: Empty string '' on most beats, OR a punchy 1-2 word UPPERCASE exclamation on 4-5 peak beats.\n"
        "   - `panel_idx`: Integer 0..15 mapping this beat to its visual panel.\n"
        "   - `zoom`: 1.0 normally, or 1.18 when sharing a panel with the previous beat.\n"
        "   - `dramatic_pause`: true on major emotional turns/reveals (~4-6 beats), false otherwise."
    )
    schema = {
        "type": "OBJECT",
        "properties": {
            "title": {"type": "STRING"},
            "cricketer_name": {"type": "STRING"},
            "hero_desc": {"type": "STRING"},
            "panels": {
                "type": "ARRAY",
                "items": {
                    "type": "OBJECT",
                    "properties": {
                        "idx": {"type": "INTEGER"},
                        "scene": {"type": "STRING"},
                        "mood": {"type": "STRING"},
                    },
                    "required": ["idx", "scene", "mood"],
                },
            },
            "scenes": {
                "type": "ARRAY",
                "items": {
                    "type": "OBJECT",
                    "properties": {
                        "devanagari": {"type": "STRING"},
                        "roman": {"type": "STRING"},
                        "acting_tag": {"type": "STRING"},
                        "top_strip": {"type": "STRING"},
                        "bubble": {"type": "STRING"},
                        "panel_idx": {"type": "INTEGER"},
                        "zoom": {"type": "NUMBER"},
                        "dramatic_pause": {"type": "BOOLEAN"},
                    },
                    "required": ["devanagari", "roman", "acting_tag", "top_strip", "bubble", "panel_idx", "zoom", "dramatic_pause"],
                },
            },
        },
        "required": ["title", "cricketer_name", "hero_desc", "panels", "scenes"],
    }
    plan = gemini_json(headers, prompt, schema, timeout=50)
    panels = sorted(plan["panels"], key=lambda x: x["idx"])
    while len(panels) < 16:
        panels.append(dict(panels[-1], idx=len(panels)))
    plan["panels"] = panels[:16]
    n_sc = max(1, len(plan["scenes"]))
    hero_tokens = [t.lower() for t in re.findall(r"[A-Za-z0-9]+", str(plan.get("cricketer_name") or "")) if len(t) >= 4]
    reveal_idx = n_sc
    for idx_s, sc in enumerate(plan["scenes"]):
        rom_low = str(sc.get("roman") or "").lower()
        if "naam" in rom_low or any(re.search(rf"\b{re.escape(tok)}\b", rom_low) for tok in hero_tokens):
            reveal_idx = idx_s
            break
    used_panels: set[int] = set()
    for idx_s, sc in enumerate(plan["scenes"]):
        if n_sc <= 16:
            # Clean 1-to-1 sequential mapping so short 10-12 scene Reels have zero wasted panels!
            sc["panel_idx"] = idx_s
            sc["zoom"] = 1.0
        else:
            # Smooth monotonic mapping across all 16 panels (0..15) for longer scripts
            ideal_p = min(15, int(round(idx_s * 15.0 / max(1, n_sc - 1))))
            raw_p = max(0, min(15, int(sc.get("panel_idx", ideal_p))))
            p_final = ideal_p if abs(raw_p - ideal_p) > 1 else raw_p
            if idx_s > 0:
                prev_p = plan["scenes"][idx_s - 1]["panel_idx"]
                p_final = max(prev_p, min(prev_p + 1, p_final))
            sc["panel_idx"] = p_final
            sc["zoom"] = 1.16 if p_final in used_panels else 1.0
            used_panels.add(p_final)
        st = sc["top_strip"].upper().replace(" - ", " \u2014 ").replace("--", "\u2014").strip(" \u2014-")
        parts_st = [p.strip(" \u2014-") for p in st.split("\u2014") if p.strip(" \u2014-")]
        if len(parts_st) >= 2:
            st = f"{parts_st[0]} \u2014 {parts_st[1]}"
        elif parts_st and " " in parts_st[0]:
            ws = parts_st[0].split()
            mid = max(1, len(ws) // 2)
            st = " ".join(ws[:mid]) + " \u2014 " + " ".join(ws[mid:])
        elif parts_st:
            st = parts_st[0]
        if idx_s < reveal_idx and hero_tokens:
            st_low = st.lower()
            if any(re.search(rf"\b{re.escape(tok)}\b", st_low) for tok in hero_tokens):
                st = "KAUN HAI YEH \u2014 END TAK DEKHO"
        sc["top_strip"] = st
    return plan


def build_tts_payload(act_scenes: list[dict], *, with_prompt_prefix: bool = False) -> str:
    """Build clean Devanagari-only flowing Hindi paragraph (no inline [tags] or double-newline stutters!)."""
    clean_lines = " ".join(
        re.sub(r"\[[^\]]*\]", "", str(sc.get("devanagari") or "")).strip()
        for sc in act_scenes
        if str(sc.get("devanagari") or "").strip()
    )
    if with_prompt_prefix:
        return f"Say in a warm, emotional, crisp Indian storyteller voice with natural pauses:\n{clean_lines}"
    return clean_lines


def synth_act(headers: dict, voice: str, work_dir: Path, act_idx: int, act_scenes: list[dict]) -> Path:
    models = [
        "gemini-3.8-flash-tts",
        "gemini-3.8-flash-lite-tts",
        "gemini-3.1-flash-tts-preview",
        "gemini-2.5-flash-preview-tts",
    ]
    last_err = ""
    for m in models:
        txt_payload = build_tts_payload(act_scenes, with_prompt_prefix=("2.5" in m))
        body = {
            "contents": [{"parts": [{"text": txt_payload}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}},
            },
        }
        for _ in range(2):
            try:
                r = requests.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent",
                    headers=headers, json=body, timeout=75,
                )
            except requests.RequestException as exc:
                last_err = f"{m} timeout/network: {exc}"
                time.sleep(1.5)
                continue
            if r.status_code == 200:
                part = r.json()["candidates"][0]["content"]["parts"][0]["inlineData"]
                raw = base64.b64decode(part["data"])
                rp = work_dir / f"_act_raw_{act_idx}.wav"
                if raw[:4] == b"RIFF":
                    rp.write_bytes(raw)
                else:
                    with wave.open(str(rp), "wb") as wf:
                        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(24000); wf.writeframes(raw)
                out_p = work_dir / f"act_{act_idx}.wav"
                af = "silenceremove=start_periods=1:start_threshold=-42dB,areverse,silenceremove=start_periods=1:start_threshold=-42dB,areverse"
                subprocess.run(
                    ["ffmpeg", "-y", "-loglevel", "error", "-i", str(rp), "-af", af,
                     "-ar", "44100", "-ac", "1", "-c:a", "pcm_s16le", str(out_p)],
                    check=True,
                )
                rp.unlink(missing_ok=True)
                print(f"TTS act {act_idx} OK via {m} (voice={voice})")
                return out_p
            last_err = f"{m} HTTP {r.status_code}: {r.text[:140]}"
            if r.status_code == 503:
                time.sleep(1.5)
                continue
            break
    raise RuntimeError(f"All Gemini TTS models failed on act {act_idx}: {last_err}")


def read_pcm(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as wf:
        sr = wf.getframerate()
        pcm = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16)
    return pcm, sr


def rms_db(pcm: np.ndarray, sr: int, hop_s: float = 0.01, win_s: float = 0.025):
    hop = int(sr * hop_s)
    win = int(sr * win_s)
    n = max(1, (len(pcm) - win) // hop + 1)
    f = pcm.astype(np.float32) / 32768.0
    cs = np.concatenate([[0.0], np.cumsum(f * f)])
    st = np.arange(n) * hop
    r = np.sqrt((cs[st + win] - cs[st]) / win + 1e-12)
    db = 20.0 * np.log10(r + 1e-7)
    return np.convolve(db, np.ones(5) / 5.0, mode="same"), hop


def snap_valley(db: np.ndarray, hop: int, sr: int, approx_s: float, window_s: float = 0.48) -> int:
    c = int(approx_s * sr / hop)
    w = int(window_s * sr / hop)
    lo = max(4, c - w)
    hi = min(len(db) - 4, c + w)
    if hi <= lo:
        return max(0, c * hop)
    return (lo + int(np.argmin(db[lo:hi + 1]))) * hop


def align_and_split_act(headers: dict, wav_path: Path, act_scenes: list[dict]) -> list[tuple[np.ndarray, int]]:
    pcm, sr = read_pcm(wav_path)
    dur_total = len(pcm) / float(sr)
    n_lines = len(act_scenes)
    if n_lines == 1:
        return [(pcm, sr)]

    wav_b64 = base64.b64encode(wav_path.read_bytes()).decode("ascii")
    prompt = (
        f"Listen carefully to this {dur_total:.2f}s Hindi voiceover audio and return the exact start and end "
        f"timestamps in seconds for each of these {n_lines} sentences:\n"
        + "\n".join(f"{i+1}. {sc['devanagari']}" for i, sc in enumerate(act_scenes))
    )
    schema = {
        "type": "OBJECT",
        "properties": {
            "segments": {
                "type": "ARRAY",
                "items": {
                    "type": "OBJECT",
                    "properties": {
                        "idx": {"type": "INTEGER"},
                        "start": {"type": "NUMBER"},
                        "end": {"type": "NUMBER"},
                    },
                    "required": ["idx", "start", "end"],
                },
            }
        },
        "required": ["segments"],
    }
    try:
        aligned = gemini_json(headers, prompt, schema, audio_b64=wav_b64, timeout=40)
        segs = sorted(aligned.get("segments") or [], key=lambda x: x["idx"])
        approx_bounds = [float(segs[k]["end"]) for k in range(min(n_lines - 1, len(segs)))]
    except Exception as exc:  # noqa: BLE001
        print("Multimodal align fallback to proportional:", exc)
        approx_bounds = []

    if len(approx_bounds) != n_lines - 1:
        weights = np.array([max(5, len(sc["devanagari"])) for sc in act_scenes], dtype=np.float64)
        cum = np.cumsum(weights) / weights.sum() * dur_total
        approx_bounds = [float(x) for x in cum[:-1]]

    db, hop = rms_db(pcm, sr)
    pts = [0] + [snap_valley(db, hop, sr, b, 0.48) for b in approx_bounds] + [len(pcm)]
    for k in range(1, len(pts)):
        if pts[k] <= pts[k - 1] + int(0.35 * sr):
            pts[k] = min(len(pcm), pts[k - 1] + int(0.75 * sr))

    thr = int(32768 * (10 ** (-41.0 / 20.0)))
    ihop = int(sr * 0.01)
    ithr = 10 ** (-40.0 / 20.0)
    clips = []
    for k in range(n_lines):
        seg = pcm[pts[k]:pts[k + 1]]
        nz = np.flatnonzero(np.abs(seg) > thr)
        if len(nz) > 0:
            a = max(0, int(nz[0]) - int(sr * 0.03))
            b = min(len(seg), int(nz[-1]) + int(sr * 0.06))
            seg = seg[a:b]
        f_abs = np.abs(seg.astype(np.float32)) / 32768.0
        nf = len(seg) // ihop
        keep, srun = [], 0
        for fi in range(nf):
            sl = seg[fi * ihop:(fi + 1) * ihop]
            if f_abs[fi * ihop:(fi + 1) * ihop].max() > ithr:
                srun = 0; keep.append(sl)
            else:
                srun += 1
                if srun <= 25:
                    keep.append(sl)
        if nf * ihop < len(seg):
            keep.append(seg[nf * ihop:])
        clips.append((np.concatenate(keep) if keep else seg, sr))
    return clips


def main(argv=None) -> int:
    t0 = time.time()
    ap = argparse.ArgumentParser(description="Plan storyboard & generate Gemini TTS voiceover.")
    ap.add_argument("--script", default="", help="Path to script .txt file")
    ap.add_argument("--page", default="", help="Optional config.yaml page key (reads voice & niche)")
    ap.add_argument("--voice", default="", help="Override Gemini TTS voice (default from page or Charon)")
    ap.add_argument("--work-dir", default=str(HERE / "out"), help="Output working directory")
    args = ap.parse_args(argv)

    work_dir = Path(args.work_dir).resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    script_path = Path(args.script) if args.script else (work_dir / "script.txt")
    if not script_path.exists():
        raise SystemExit(f"Script file not found: {script_path}")

    api_key, voice, niche = _load_env_and_page(args.page.strip(), args.voice)
    headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
    raw_script = script_path.read_text(encoding="utf-8").strip()

    plan = build_plan(headers, raw_script, niche=niche)
    # If `jersey-reel` skill pre-generated exact <=32-char documentary top_strips, preserve them directly!
    strips_file = work_dir / "top_strips.json"
    if strips_file.exists():
        try:
            preset_strips = json.loads(strips_file.read_text(encoding="utf-8"))
            if isinstance(preset_strips, list) and preset_strips:
                n_s = len(plan["scenes"])
                for idx_s, sc in enumerate(plan["scenes"]):
                    mapped = min(len(preset_strips) - 1, int(round(idx_s * (len(preset_strips) - 1) / max(1, n_s - 1))))
                    sc["top_strip"] = str(preset_strips[mapped]).upper().strip()[:32]
        except Exception:  # noqa: BLE001
            pass
    hero_name = str(plan.get("cricketer_name") or "").strip()
    if hero_name:
        ref_p = fetch_cricketer_portrait(hero_name, work_dir / "ref_portrait.jpg")
        if ref_p:
            plan["ref_portrait"] = str(ref_p)
            print(f"REAL LIKENESS PORTRAIT FETCHED ({hero_name}) -> {ref_p}")
    (work_dir / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    scenes = plan["scenes"]
    print(f"PLAN READY ({len(scenes)} scenes, 16 panels / 4x 2x2 grids) in {time.time() - t0:.1f}s")

    mid = max(1, len(scenes) // 2)
    acts = [scenes[:mid], scenes[mid:]] if len(scenes) > 1 else [scenes]
    with ThreadPoolExecutor(max_workers=2) as ex:
        act_wavs = list(ex.map(lambda p: synth_act(headers, voice, work_dir, p[0], p[1]), enumerate(acts)))
    with ThreadPoolExecutor(max_workers=2) as ex:
        split_acts = list(ex.map(lambda p: align_and_split_act(headers, p[0], p[1]), zip(act_wavs, acts)))

    all_clips = [c for sub in split_acts for c in sub]
    sr = all_clips[0][1]

    est_pauses = sum(0.06 if i == len(scenes) - 1 else (0.22 if scenes[i].get("dramatic_pause") else 0.12) for i in range(len(scenes)))
    raw_speech_s = sum(len(c[0]) / float(sr) for c in all_clips)
    est_total = raw_speech_s + est_pauses
    # Calm deep storytelling cadence (~180 WPM like @shreyesbagall — never rushed; compress only if >48s)
    tempo = 1.00
    if est_total > 48.0:
        tempo = min(1.12, raw_speech_s / max(10.0, 46.0 - est_pauses))
    elif est_total > 34.0 and len(raw_script.split()) <= 105:
        tempo = 1.04

    full_pieces = []
    timeline = []
    for idx, ((seg, _), sc) in enumerate(zip(all_clips, scenes)):
        if abs(tempo - 1.0) > 0.015:
            ti = work_dir / f"_ti_{idx}.wav"
            to = work_dir / f"_to_{idx}.wav"
            with wave.open(str(ti), "wb") as wf:
                wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(sr); wf.writeframes(seg.tobytes())
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(ti), "-af", f"atempo={tempo:.4f}",
                            "-ar", str(sr), "-ac", "1", "-c:a", "pcm_s16le", str(to)], check=True)
            seg, _ = read_pcm(to)
            ti.unlink(missing_ok=True); to.unlink(missing_ok=True)

        # 60ms invisible loop tail on final beat; preserve relational share nudge from `jersey-reel` if present!
        pad_s = 0.06 if idx == len(scenes) - 1 else (0.22 if sc.get("dramatic_pause") else 0.12)
        if idx == len(scenes) - 1:
            cur_st = str(sc.get("top_strip") or "").upper()
            if "BHEJO" not in cur_st and "SHARE" not in cur_st:
                sc = {**sc, "top_strip": "HAAR MAANNE WALE \u2014 DOST KO BHEJO"}
        block = np.concatenate([seg, np.zeros(int(sr * pad_s), dtype=np.int16)])
        full_pieces.append(block)

        dur = len(block) / float(sr)
        speech_dur = len(seg) / float(sr)
        rom = sc["roman"]
        rwords = [w for w in rom.replace("\u2014", " ").replace("--", " ").split() if w.strip(".,!?\u2026")]
        sp0 = 0.02
        sp1 = max(sp0 + 0.1, speech_dur - 0.02)
        weights = [len(w.strip(".,!?\u2026-")) + 1.2 + (1.6 if w.endswith((",", "\u2026", "...")) else 0.0) for w in rwords]
        tot = max(sum(weights), 1.0)
        t = sp0
        timed = []
        for w, wt in zip(rwords, weights):
            wd = (sp1 - sp0) * (wt / tot)
            timed.append([round(t, 3), round(t + wd, 3), w])
            t += wd

        timeline.append({**sc, "dur": round(dur, 3), "words": timed})
        print(f"  [{idx+1:2d}] {dur:.2f}s (panel {sc['panel_idx']:2d}) | {rom}")

    raw_track = work_dir / "voice_raw.wav"
    with wave.open(str(raw_track), "wb") as wf:
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(sr); wf.writeframes(np.concatenate(full_pieces).tobytes())
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw_track),
         "-af", "loudnorm=I=-14:TP=-1.5:LRA=9", "-ar", "48000", "-ac", "2",
         str(work_dir / "voice_track.wav")],
        check=True,
    )
    raw_track.unlink(missing_ok=True)
    (work_dir / "timeline.json").write_text(
        json.dumps({"title": plan["title"], "hero_desc": plan["hero_desc"], "page": args.page, "scenes": timeline},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"STEP 1 COMPLETE in {time.time() - t0:.1f}s | TOTAL REEL: {sum(x['dur'] for x in timeline):.2f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
