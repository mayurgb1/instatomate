"""Synthesize & word-align the 24-beat Hindi voiceover for the 1:1 Xerox Virat Kohli Reel.

Uses Gemini TTS (`Charon` via `GEMINI_API_KEY` from `.env`) in 4 emotional 6-line acts,
strictly hiding name, nickname, and jersey number (`18`) until S21 (~82% mark!).
Saves:
  - tools/puppet_reel/out/virat_xerox/voice_track.wav (44100 Hz mono)
  - tools/puppet_reel/out/virat_xerox/timeline.json
"""
from __future__ import annotations

import json
import os
import sys
import time
import wave
from pathlib import Path

import numpy as np
from dotenv import load_dotenv

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.puppet_reel.build_jemimah_voice import (  # noqa: E402
    align_words_multimodal,
    synth_emotional_act,
)
from tools.puppet_reel.plan_and_voice import (  # noqa: E402
    align_and_split_act,
    read_pcm,
)
import tools.puppet_reel.build_jemimah_voice as _bjv  # noqa: E402

WORK_DIR = HERE / "out" / "virat_xerox"
# Redirect helper synth_emotional_act output directory to virat_xerox!
_bjv.WORK_DIR = WORK_DIR

# 24-beat original fact-verified Hinglish script (ZERO name/nickname/#18 before S21!)
BEATS = [
    # Act 1: 3 AM Wound Hook + Scooter Origin (0..5)
    {
        "shot": 1, "wipe_in": "start", "pause_after": 0.30,
        "devanagari": "रात ढाई बजे, घर में सबसे बड़ा तूफ़ान आ गया।",
        "roman": "Raat dhai baje ghar mein sabse bada toofan aa gaya.",
        "top_strip": "19 DEC 2006 — 2:30 AM", "top_strip_2": "",
    },
    {
        "shot": 2, "wipe_in": "h_rl", "pause_after": 0.26,
        "devanagari": "उसी लड़के के पापा ने नौ साल की उम्र में उसे स्कूटर पे बिठाया था।",
        "roman": "Usi ladke ke papa ne nau saal ki umar mein use scooter pe bithaya tha.",
        "top_strip": "1998 — WEST DELHI", "top_strip_2": "",
    },
    {
        "shot": 3, "wipe_in": "h_rl", "pause_after": 0.24,
        "devanagari": "आगे किट बैग, पीछे बेटा, रोज़ एकेडमी छोड़ने जाते थे।",
        "roman": "Aage kit bag peeche beta roz academy chhodne jaate the.",
        "top_strip": "PAPA KA SCOOTER", "top_strip_2": "",
    },
    {
        "shot": 4, "wipe_in": "v_bt", "pause_after": 0.42,
        "devanagari": "हर सुबह एक ही सपना — बेटा इंडिया के लिए खेलेगा।",
        "roman": "Har subah ek hi sapna beta India ke liye khelega.",
        "top_strip": "EK HI SAPNA", "top_strip_2": "TEAM INDIA",
    },
    {
        "shot": 5, "wipe_in": "h_rl", "pause_after": 0.34,
        "devanagari": "दिसंबर दो हज़ार छह, फिरोज़ शाह कोटला का बड़ा रणजी मैच।",
        "roman": "December 2006 Feroz Shah Kotla ka bada Ranji match.",
        "top_strip": "DELHI VS KARNATAKA", "top_strip_2": "446 RUN",
    },
    {
        "shot": 6, "wipe_in": "h_rl", "pause_after": 0.32,
        "devanagari": "दिल्ली मुश्किल में थी, वो चालीस रन बना कर नाबाद लौटा।",
        "roman": "Delhi mushkil mein thi woh 40 run bana kar naabaad lauta.",
        "top_strip": "40* NAABAAD", "top_strip_2": "",
    },
    # Act 2: Father's Loss -> Heartbreak -> Unthinkable Choice (6..11)
    {
        "shot": 7, "wipe_in": "v_bt", "pause_after": 0.50,
        "devanagari": "और उसी रात, पापा हमेशा के लिए चले गए।",
        "roman": "Aur usi raat papa hamesha ke liye chale gaye.",
        "top_strip": "19 DEC — RAAT", "top_strip_2": "",
    },
    {
        "shot": 8, "wipe_in": "h_rl", "pause_after": 0.34,
        "devanagari": "बेटा वहीं पापा के पास बैठा रहा, पूरा घर बिखर गया।",
        "roman": "Beta wahin papa ke paas baitha raha poora ghar bikhar gaya.",
        "top_strip": "GUM KI RAAT", "top_strip_2": "",
    },
    {
        "shot": 9, "wipe_in": "h_rl", "pause_after": 0.36,
        "devanagari": "सब ने सोचा, अब ये लड़का मैदान पर नहीं लौटेगा।",
        "roman": "Sab ne socha ab yeh ladka maidan par nahi lautega.",
        "top_strip": "KOI UMEED NAHI", "top_strip_2": "",
    },
    {
        "shot": 10, "wipe_in": "v_bt", "pause_after": 0.50,
        "devanagari": "अंदर टूटा हुआ दिल, आंखों में सूखे आंसू।",
        "roman": "Andar toota hua dil aankhon mein sookhe aansu.",
        "top_strip": "BINA AANSU", "top_strip_2": "",
    },
    {
        "shot": 11, "wipe_in": "h_rl", "pause_after": 0.34,
        "devanagari": "सुबह कोच को फ़ोन किया, बोला सर... मैं खेलूंगा।",
        "roman": "Subah coach ko phone kiya bola sir main khelunga.",
        "top_strip": "MAIN KHELUNGA", "top_strip_2": "",
    },
    {
        "shot": 12, "wipe_in": "h_rl", "pause_after": 0.46,
        "devanagari": "क्योंकि अधूरा मैच छोड़ना उसके लिए पाप था।",
        "roman": "Kyunki adhoora match chhodna uske liye paap tha.",
        "top_strip": "ZIMMEDARI", "top_strip_2": "",
    },
    # Act 3: Morning Walkout -> Silence -> 90 Runs -> Follow-On Saved (12..17)
    {
        "shot": 13, "wipe_in": "h_rl", "pause_after": 0.32,
        "devanagari": "अगली सुबह कोटला का मैदान बिल्कुल शांत था।",
        "roman": "Agli subah Kotla ka maidan bilkul shaant tha.",
        "top_strip": "AGLI SUBAH — KOTLA", "top_strip_2": "",
    },
    {
        "shot": 14, "wipe_in": "h_rl", "pause_after": 0.30,
        "devanagari": "सामने कर्नाटक के तेज़ गेंदबाज़ तैयार खड़े थे।",
        "roman": "Saamne Karnataka ke tez gendbaaz taiyaar khade the.",
        "top_strip": "FOLLOW-ON KA KHATRA", "top_strip_2": "",
    },
    {
        "shot": 15, "wipe_in": "v_bt", "pause_after": 0.30,
        "devanagari": "ड्रेसिंग रूम में एक भी आवाज़ नहीं थी।",
        "roman": "Dressing room mein ek bhi aawaz nahi thi.",
        "top_strip": "KHAMOSHI", "top_strip_2": "",
    },
    {
        "shot": 16, "wipe_in": "h_rl", "pause_after": 0.34,
        "devanagari": "लड़का सफेद जर्सी पहन कर चुपचाप पैड बांध रहा था।",
        "roman": "Ladka safed jersey pehen kar chupchap pad baandh raha tha.",
        "top_strip": "SAFED JERSEY", "top_strip_2": "BINA DAR",
    },
    {
        "shot": 17, "wipe_in": "v_bt", "pause_after": 0.44,
        "devanagari": "हर गेंद पर पापा की याद, हर शॉट में सिर्फ़ जिद।",
        "roman": "Har gend par papa ki yaad har shot mein sirf zid.",
        "top_strip": "SIRF ZID", "top_strip_2": "",
    },
    {
        "shot": 18, "wipe_in": "h_rl", "pause_after": 0.32,
        "devanagari": "कवर ड्राइव दर कवर ड्राइव, वो डटा रहा।",
        "roman": "Cover drive dar cover drive woh data raha.",
        "top_strip": "WOH DATA RAHA", "top_strip_2": "",
    },
    # Act 4: 90 Runs -> Cremation -> Delayed Reveal (~82%) -> Scooter Callback (18..23)
    {
        "shot": 19, "wipe_in": "h_rl", "pause_after": 0.34,
        "devanagari": "नब्बे रन बना कर दिल्ली का फॉलो-ऑन बचाया।",
        "roman": "90 run bana kar Delhi ka follow-on bachaya.",
        "top_strip": "", "top_strip_2": "",
    },
    {
        "shot": 20, "wipe_in": "v_bt", "pause_after": 0.44,
        "devanagari": "आउट होते ही पैड उतारे और सीधा पापा की अंतिम विदाई में गया।",
        "roman": "Out hote hi pad utaare aur seedha papa ki antim vidai mein gaya.",
        "top_strip": "SEEDHA ANTIM VIDAI", "top_strip_2": "",
    },
    {
        "shot": 21, "wipe_in": "h_rl", "pause_after": 0.56,
        "devanagari": "नाम — विराट कोहली!",
        "roman": "Naam Virat Kohli!",
        "top_strip": "", "top_strip_2": "",
    },
    {
        "shot": 22, "wipe_in": "h_rl", "pause_after": 0.38,
        "devanagari": "उस सुबह ने एक लड़के को चट्टान बना दिया।",
        "roman": "Us subah ne ek ladke ko chattan bana diya.",
        "top_strip": "ASLI TURNING POINT", "top_strip_2": "",
    },
    {
        "shot": 23, "wipe_in": "h_rl", "pause_after": 0.44,
        "devanagari": "जो पापा के स्कूटर से चला था, उसने दुनिया भर में नाम रोशन किया।",
        "roman": "Jo papa ke scooter se chala tha usne duniya bhar mein naam roshan kiya.",
        "top_strip": "WORLD CHAMPION", "top_strip_2": "",
    },
    {
        "shot": 24, "wipe_in": "v_bt", "pause_after": 0.55,
        "devanagari": "उस रात एक बेटा टूटा था, अगली सुबह एक लिजेंड पैदा हुआ।",
        "roman": "Us raat ek beta toota tha agli subah ek legend paida hua.",
        "top_strip": "HAAR NA MAANNE WALE KO BHEJO", "top_strip_2": "",
    },
]

ACT_STYLES = [
    "deep, intimate Indian male storyteller voice opening with hushed midnight tension then shifting to warm nostalgic childhood affection",
    "quiet, heavy, deeply emotional Indian male storyteller voice carrying real heartbreak and silent strength, never melodramatic or shouting",
    "focused, calm, steady cinematic Indian male storyteller voice building unmistakable grit and quiet resolve",
    "powerful, proud, goosebumps Indian male storyteller voice rising warmly on the name reveal and closing softly with reverence",
]


def main() -> int:
    t0 = time.time()
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    load_dotenv(REPO_ROOT / ".env")
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise SystemExit("GEMINI_API_KEY missing in .env")
    headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
    voice = "Charon"

    acts = [BEATS[i:i + 6] for i in range(0, 24, 6)]
    act_clips: list[tuple[np.ndarray, int]] = []
    for ai, act in enumerate(acts):
        wav_p = synth_emotional_act(headers, voice, ai, act, ACT_STYLES[ai])
        split = align_and_split_act(headers, wav_p, act)
        act_clips.extend(split)
        time.sleep(0.6)

    assert len(act_clips) == len(BEATS), f"Expected 24 clips, got {len(act_clips)}"
    sr = act_clips[0][1]

    lead_silence_s = 0.16
    pauses = [b["pause_after"] for b in BEATS]
    raw_speech_s = sum(len(c[0]) / float(sr) for c in act_clips)
    est_total = lead_silence_s + raw_speech_s + sum(pauses)
    tempo = 1.00
    if est_total > 55.0:
        tempo = min(1.16, raw_speech_s / max(15.0, 52.5 - lead_silence_s - sum(pauses)))
    elif est_total < 46.5:
        tempo = max(0.90, raw_speech_s / max(15.0, 49.5 - lead_silence_s - sum(pauses)))
    print(f"[PACE] raw_speech={raw_speech_s:.2f}s pauses={sum(pauses):.2f}s est={est_total:.2f}s -> tempo={tempo:.3f}")

    import subprocess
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

        seg_wav = WORK_DIR / f"_seg_{idx:02d}.wav"
        with wave.open(str(seg_wav), "wb") as wf:
            wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(sr); wf.writeframes(seg.tobytes())
        seg_s = len(seg) / float(sr)
        words = align_words_multimodal(headers, seg_wav, beat["roman"], seg_s)
        seg_wav.unlink(missing_ok=True)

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
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(sr); wf.writeframes(full_pcm.tobytes())

    total_dur = len(full_pcm) / float(sr)
    reveal_s = scenes_out[20]["start_s"]
    timeline = {
        "title": "Virat Kohli — 1:1 Xerox",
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
