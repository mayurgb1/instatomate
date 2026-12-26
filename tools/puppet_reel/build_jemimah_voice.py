"""Synthesize & word-align the 24-beat Hindi voiceover for the 1:1 Xerox Jemimah Rodrigues Reel.

Uses Gemini TTS (`Charon` via `GEMINI_API_KEY` from `.env`) in 4 emotional 6-line acts,
aligns every beat + word with Gemini multimodal timestamps + RMS valley snapping,
and saves:
  - tools/puppet_reel/out/jemimah_xerox/voice_track.wav (44100 Hz mono)
  - tools/puppet_reel/out/jemimah_xerox/timeline.json
"""
from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import sys
import time
import wave
from pathlib import Path

import numpy as np
import requests
from dotenv import load_dotenv

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.puppet_reel.plan_and_voice import (  # noqa: E402
    align_and_split_act,
    gemini_json,
    read_pcm,
)

WORK_DIR = HERE / "out" / "jemimah_xerox"

# Exact 24-beat storyboard matching SHREYESBAGALL_XEROX_BLUEPRINT.md Section 4 1:1
BEATS = [
    # Act 1: Hook + Warm Childhood Origin (0..5)
    {
        "shot": 1, "wipe_in": "start", "pause_after": 0.28,
        "devanagari": "वर्ल्ड कप के बीच वो रोज़ रोती थी।",
        "roman": "World Cup ke beech woh roz roti thi.",
        "top_strip": "WORLD CUP MEIN AANSU", "top_strip_2": "",
    },
    {
        "shot": 2, "wipe_in": "h_rl", "pause_after": 0.26,
        "devanagari": "बचपन में दो भाइयों को बॉलिंग करती थी।",
        "roman": "Bachpan mein do bhaiyon ko bowling karti thi.",
        "top_strip": "DO BHAI, EK BOWLER", "top_strip_2": "",
    },
    {
        "shot": 3, "wipe_in": "h_rl", "pause_after": 0.24,
        "devanagari": "पापा ही उसके कोच थे।",
        "roman": "Papa hi uske coach the.",
        "top_strip": "PAPA = COACH", "top_strip_2": "",
    },
    {
        "shot": 4, "wipe_in": "v_bt", "pause_after": 0.46,
        "devanagari": "एक हाथ में हॉकी, एक हाथ में बैट।",
        "roman": "Ek haath mein hockey, ek haath mein bat.",
        "top_strip": "HOCKEY", "top_strip_2": "AUR BAT!",
    },
    {
        "shot": 5, "wipe_in": "h_rl", "pause_after": 0.52,
        "devanagari": "फिर दो हज़ार बाईस... वर्ल्ड कप की टीम से... बाहर।",
        "roman": "Phir 2022 World Cup ki team se... baahar.",
        "top_strip": "2022", "top_strip_2": "TEAM SE BAAHAR",
    },
    {
        "shot": 6, "wipe_in": "h_rl", "pause_after": 0.30,
        "devanagari": "वो लौटी, मेहनत करके।",
        "roman": "Woh lauti mehnat karke.",
        "top_strip": "MEHNAT", "top_strip_2": "",
    },
    # Act 2: 2025 Hope -> Collapse -> Anxiety -> Teammates (6..11)
    {
        "shot": 7, "wipe_in": "v_bt", "pause_after": 0.50,
        "devanagari": "दो हज़ार पच्चीस... घर का वर्ल्ड कप।",
        "roman": "2025 ghar ka World Cup.",
        "top_strip": "2025", "top_strip_2": "GHAR KA WORLD CUP",
    },
    {
        "shot": 8, "wipe_in": "h_rl", "pause_after": 0.28,
        "devanagari": "दो बार ज़ीरो पर आउट।",
        "roman": "Do baar zero par out.",
        "top_strip": "", "top_strip_2": "",
    },
    {
        "shot": 9, "wipe_in": "h_rl", "pause_after": 0.34,
        "devanagari": "फिर एक मैच में, टीम से ही बाहर।",
        "roman": "Phir ek match mein team se hi baahar.",
        "top_strip": "TEAM SE HI BAAHAR", "top_strip_2": "",
    },
    {
        "shot": 10, "wipe_in": "v_bt", "pause_after": 0.52,
        "devanagari": "अंदर घबराहट।",
        "roman": "Andar ghabrahat.",
        "top_strip": "GHABRAHAT", "top_strip_2": "",
    },
    {
        "shot": 11, "wipe_in": "h_rl", "pause_after": 0.34,
        "devanagari": "मां को फ़ोन और आंसू।",
        "roman": "Maa ko phone aur aansu.",
        "top_strip": "MAA KO PHONE", "top_strip_2": "",
    },
    {
        "shot": 12, "wipe_in": "h_rl", "pause_after": 0.50,
        "devanagari": "सहेलियां बस उसके पास बैठ जाती थीं।",
        "roman": "Saheliyan bas uske paas baith jaati thi.",
        "top_strip": "SAHELIYAN", "top_strip_2": "",
    },
    # Act 3: Semifinal Pivot -> Shower -> No. 3 -> 339 -> Bat Action (12..17)
    {
        "shot": 13, "wipe_in": "h_rl", "pause_after": 0.30,
        "devanagari": "फिर सेमीफ़ाइनल।",
        "roman": "Phir semifinal.",
        "top_strip": "SEMIFINAL", "top_strip_2": "",
    },
    {
        "shot": 14, "wipe_in": "h_rl", "pause_after": 0.32,
        "devanagari": "सामने ऑस्ट्रेलिया।",
        "roman": "Saamne Australia.",
        "top_strip": "SAAMNE: AUSTRALIA", "top_strip_2": "",
    },
    {
        "shot": 15, "wipe_in": "v_bt", "pause_after": 0.28,
        "devanagari": "वो नहा रही थी।",
        "roman": "Woh naha rahi thi.",
        "top_strip": "JEMI! JALDI!", "top_strip_2": "",
    },
    {
        "shot": 16, "wipe_in": "h_rl", "pause_after": 0.36,
        "devanagari": "पांच मिनट पहले पता चला, नंबर तीन पर जाना है।",
        "roman": "Paanch minute pehle pata chala number teen par jaana hai.",
        "top_strip": "5 MINUTE", "top_strip_2": "NUMBER 3!",
    },
    {
        "shot": 17, "wipe_in": "v_bt", "pause_after": 0.48,
        "devanagari": "इतना बड़ा टारगेट कभी किसी टीम ने चेज़ नहीं किया था।",
        "roman": "Itna bada target kabhi kisi team ne chase nahi kiya tha.",
        "top_strip": "KABHI NAHI HUA", "top_strip_2": "",
    },
    {
        "shot": 18, "wipe_in": "h_rl", "pause_after": 0.32,
        "devanagari": "वो टिकी रही।",
        "roman": "Woh tiki rahi.",
        "top_strip": "TIKI RAHI", "top_strip_2": "",
    },
    # Act 4: Triumph -> Reveal (81%) -> Happy Tears -> Trophy -> Sunrise (18..23)
    {
        "shot": 19, "wipe_in": "h_rl", "pause_after": 0.34,
        "devanagari": "एक सौ सत्ताईस... नाबाद!",
        "roman": "Ek sau sattais naabaad!",
        "top_strip": "", "top_strip_2": "",
    },
    {
        "shot": 20, "wipe_in": "v_bt", "pause_after": 0.46,
        "devanagari": "इंडिया फ़ाइनल में!",
        "roman": "India final mein!",
        "top_strip": "INDIA FINAL MEIN", "top_strip_2": "",
    },
    {
        "shot": 21, "wipe_in": "h_rl", "pause_after": 0.56,
        "devanagari": "जेमिमा रॉड्रिग्स!",
        "roman": "Jemimah Rodrigues!",
        "top_strip": "", "top_strip_2": "",
    },
    {
        "shot": 22, "wipe_in": "h_rl", "pause_after": 0.40,
        "devanagari": "वो फिर रोई... इस बार खुशी से।",
        "roman": "Woh phir royi... is baar khushi se.",
        "top_strip": "PHIR AANSU...", "top_strip_2": "KHUSHI KE AANSU",
    },
    {
        "shot": 23, "wipe_in": "h_rl", "pause_after": 0.50,
        "devanagari": "कुछ दिन बाद हाथ में वर्ल्ड कप था।",
        "roman": "Kuch din baad haath mein World Cup tha.",
        "top_strip": "WORLD CUP!", "top_strip_2": "",
    },
    {
        "shot": 24, "wipe_in": "v_bt", "pause_after": 0.55,
        "devanagari": "रात कितनी भी लंबी हो, सुबह आती है।",
        "roman": "Raat kitni bhi lambi ho subah aati hai.",
        "top_strip": "SUBAH AATI HAI", "top_strip_2": "",
    },
]

ACT_STYLES = [
    "warm, intimate Indian male storyteller voice with gentle curiosity in the opening line and nostalgic warmth afterward, unhurried documentary pacing",
    "hushed, tender, deeply empathetic Indian male storyteller voice carrying quiet heartbreak and vulnerability, unhurried pauses between short lines",
    "focused, tense, rising cinematic Indian male storyteller voice building suspense carefully without shouting, crisp diction",
    "uplifting, emotional, proud Indian male storyteller voice rising warmly on the reveal and ending in calm hopeful serenity",
]


def synth_emotional_act(headers: dict, voice: str, act_idx: int, act_scenes: list[dict], style_hint: str) -> Path:
    models = [
        "gemini-2.5-flash-preview-tts",
        "gemini-3.1-flash-tts-preview",
        "gemini-3.8-flash-tts",
        "gemini-3.8-flash-lite-tts",
    ]
    clean_text = " ".join(sc["devanagari"].strip() for sc in act_scenes)
    last_err = ""
    for m in models:
        payload_txt = (
            f"Read this Hindi cricket story in a {style_hint}. "
            f"Speak ONLY the Hindi lines below clearly and naturally:\n{clean_text}"
            if "2.5" in m
            else clean_text
        )
        body = {
            "contents": [{"parts": [{"text": payload_txt}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}},
            },
        }
        for attempt in range(2):
            try:
                r = requests.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent",
                    headers=headers, json=body, timeout=90,
                )
            except requests.RequestException as exc:
                last_err = f"{m}: {exc}"
                time.sleep(2.0)
                continue
            if r.status_code == 200:
                part = r.json()["candidates"][0]["content"]["parts"][0]["inlineData"]
                raw = base64.b64decode(part["data"])
                rp = WORK_DIR / f"_act_raw_{act_idx}.wav"
                if raw[:4] == b"RIFF":
                    rp.write_bytes(raw)
                else:
                    with wave.open(str(rp), "wb") as wf:
                        wf.setnchannels(1)
                        wf.setsampwidth(2)
                        wf.setframerate(24000)
                        wf.writeframes(raw)
                out_p = WORK_DIR / f"act_{act_idx}.wav"
                af = "silenceremove=start_periods=1:start_threshold=-42dB,areverse,silenceremove=start_periods=1:start_threshold=-42dB,areverse"
                subprocess.run(
                    ["ffmpeg", "-y", "-loglevel", "error", "-i", str(rp), "-af", af,
                     "-ar", "44100", "-ac", "1", "-c:a", "pcm_s16le", str(out_p)],
                    check=True,
                )
                rp.unlink(missing_ok=True)
                print(f"[TTS] Act {act_idx + 1}/4 OK via {m} ({out_p.stat().st_size} B)")
                return out_p
            last_err = f"{m} HTTP {r.status_code}: {r.text[:180]}"
            if r.status_code in (429, 500, 502, 503):
                time.sleep(2.0 * (attempt + 1))
                continue
            break
    raise RuntimeError(f"All TTS models failed for act {act_idx}: {last_err}")


def distribute_words_weighted(roman: str, dur_s: float) -> list[list]:
    tokens = [t for t in roman.split() if t.strip()]
    if not tokens:
        return [[0.0, round(dur_s, 3), ""]]
    # Slight extra lead-in & character-weighted duration with punctuation pause bonus
    lead = min(0.06, dur_s * 0.04)
    tail = min(0.08, dur_s * 0.05)
    usable = max(0.20, dur_s - lead - tail)
    weights = []
    for t in tokens:
        clean = re.sub(r"[^A-Za-z0-9]", "", t)
        w = max(2.2, len(clean) + 1.2)
        if t.endswith((".", "!", "?", "...")):
            w += 1.6
        elif t.endswith(","):
            w += 0.9
        weights.append(w)
    tot = sum(weights)
    cur = lead
    out = []
    for t, w in zip(tokens, weights):
        wd = usable * (w / tot)
        out.append([round(cur, 3), round(cur + wd, 3), t])
        cur += wd
    return out


def align_words_multimodal(headers: dict, seg_wav: Path, roman: str, dur_s: float) -> list[list]:
    tokens = [t for t in roman.split() if t.strip()]
    if len(tokens) <= 2:
        return distribute_words_weighted(roman, dur_s)
    # Try Gemini word-level timing for tight karaoke sync on longer sentences
    if dur_s >= 1.5 and len(tokens) >= 4:
        try:
            b64 = base64.b64encode(seg_wav.read_bytes()).decode("ascii")
            prompt = (
                f"Listen to this {dur_s:.2f}s Hindi audio clip. Return the start time (seconds) "
                f"for each of these {len(tokens)} spoken words in exact order:\n"
                + " | ".join(f"{i}:{w}" for i, w in enumerate(tokens))
            )
            schema = {
                "type": "OBJECT",
                "properties": {
                    "starts": {"type": "ARRAY", "items": {"type": "NUMBER"}},
                },
                "required": ["starts"],
            }
            res = gemini_json(headers, prompt, schema, audio_b64=b64, timeout=30)
            sts = [float(x) for x in (res.get("starts") or [])]
            if len(sts) == len(tokens) and all(0.0 <= s < dur_s for s in sts):
                # Ensure monotonic non-decreasing starts
                fixed = [sts[0]]
                for s in sts[1:]:
                    fixed.append(max(fixed[-1] + 0.08, s))
                if fixed[-1] < dur_s - 0.04:
                    out = []
                    for i, t in enumerate(tokens):
                        e = fixed[i + 1] if i + 1 < len(tokens) else dur_s
                        out.append([round(fixed[i], 3), round(min(dur_s, e), 3), t])
                    return out
        except Exception as exc:  # noqa: BLE001
            print(f"  [word-align fallback] {str(exc)[:90]}")
    return distribute_words_weighted(roman, dur_s)


def main() -> int:
    t0 = time.time()
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    load_dotenv(REPO_ROOT / ".env")
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise SystemExit("GEMINI_API_KEY missing in .env")
    headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
    voice = "Charon"

    # Synthesize 4 acts of 6 beats sequentially/calmly (avoid TTS 503 spikes)
    acts = [BEATS[i:i + 6] for i in range(0, 24, 6)]
    act_clips: list[tuple[np.ndarray, int]] = []
    for ai, act in enumerate(acts):
        wav_p = synth_emotional_act(headers, voice, ai, act, ACT_STYLES[ai])
        split = align_and_split_act(headers, wav_p, act)
        act_clips.extend(split)
        time.sleep(0.6)

    assert len(act_clips) == len(BEATS), f"Expected 24 clips, got {len(act_clips)}"
    sr = act_clips[0][1]

    # Measure raw speech + calibrated pauses; gently tune tempo ONLY if total drifts outside 47..55s
    lead_silence_s = 0.16
    pauses = [b["pause_after"] for b in BEATS]
    raw_speech_s = sum(len(c[0]) / float(sr) for c in act_clips)
    est_total = lead_silence_s + raw_speech_s + sum(pauses)
    tempo = 1.00
    if est_total > 54.5:
        tempo = min(1.16, raw_speech_s / max(15.0, 52.0 - lead_silence_s - sum(pauses)))
    elif est_total < 46.5:
        tempo = max(0.90, raw_speech_s / max(15.0, 49.5 - lead_silence_s - sum(pauses)))
    print(f"[PACE] raw_speech={raw_speech_s:.2f}s pauses={sum(pauses):.2f}s est={est_total:.2f}s -> tempo={tempo:.3f}")

    full_parts = [np.zeros(int(lead_silence_s * sr), dtype=np.int16)]
    scenes_out = []
    cursor_s = lead_silence_s
    for idx, ((seg, _), beat) in enumerate(zip(act_clips, BEATS)):
        if abs(tempo - 1.0) > 0.015:
            ti = WORK_DIR / f"_ti_{idx}.wav"
            to = WORK_DIR / f"_to_{idx}.wav"
            with wave.open(str(ti), "wb") as wf:
                wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(sr); wf.writeframes(seg.tobytes())
            subprocess.run(
                ["ffmpeg", "-y", "-loglevel", "error", "-i", str(ti), "-af", f"atempo={tempo:.4f}",
                 "-ar", str(sr), "-ac", "1", "-c:a", "pcm_s16le", str(to)],
                check=True,
            )
            seg, _ = read_pcm(to)
            ti.unlink(missing_ok=True); to.unlink(missing_ok=True)

        # Save brief segment wav for optional word-align
        seg_wav = WORK_DIR / f"_seg_{idx:02d}.wav"
        with wave.open(str(seg_wav), "wb") as wf:
            wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(sr); wf.writeframes(seg.tobytes())
        seg_s = len(seg) / float(sr)
        words = align_words_multimodal(headers, seg_wav, beat["roman"], seg_s)
        seg_wav.unlink(missing_ok=True)

        # Shift scene 0 to include lead-in silence so frame 0 matches audio start cleanly
        pre_pad = lead_silence_s if idx == 0 else 0.0
        pause_s = beat["pause_after"]
        if pre_pad:
            words = [[round(w[0] + pre_pad, 3), round(w[1] + pre_pad, 3), w[2]] for w in words]

        start_s = 0.0 if idx == 0 else cursor_s
        scene_dur = pre_pad + seg_s + pause_s
        full_parts.append(seg)
        full_parts.append(np.zeros(int(round(pause_s * sr)), dtype=np.int16))
        cursor_s = start_s + scene_dur

        scenes_out.append({
            "shot": beat["shot"],
            "wipe_in": beat["wipe_in"],
            "start_s": round(start_s, 3),
            "dur": round(scene_dur, 3),
            "speech_dur": round(seg_s, 3),
            "pause_after": round(pause_s, 3),
            "roman": beat["roman"],
            "devanagari": beat["devanagari"],
            "top_strip": beat["top_strip"],
            "top_strip_2": beat["top_strip_2"],
            "words": words,
        })
        print(f"  S{beat['shot']:02d} [{start_s:5.2f}s -> {cursor_s:5.2f}s] ({scene_dur:4.2f}s) | {beat['roman']}")

    full_pcm = np.concatenate(full_parts)
    voice_wav = WORK_DIR / "voice_track.wav"
    with wave.open(str(voice_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(full_pcm.tobytes())

    total_dur = len(full_pcm) / float(sr)
    reveal_s = scenes_out[20]["start_s"]
    timeline = {
        "title": "Jemimah Rodrigues — 1:1 Xerox",
        "voice": voice,
        "sample_rate": sr,
        "total_dur": round(total_dur, 3),
        "reveal_s": round(reveal_s, 3),
        "reveal_pct": round(100.0 * reveal_s / total_dur, 1),
        "scenes": scenes_out,
    }
    (WORK_DIR / "timeline.json").write_text(json.dumps(timeline, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[DONE] voice_track.wav ({total_dur:.2f}s, reveal at {reveal_s:.2f}s = {timeline['reveal_pct']}%) in {time.time() - t0:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
