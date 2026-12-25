"""2D Skeletal Paper-Storybook Renderer (`1080x1920 @ 30fps`, Headless Chrome HTML5 Canvas + Emotional BGM).

Matches the exact viral 2D illustrated cricket storybook style:
  - Smooth 30fps articulated limbs (shoulders, elbows, hands, hips, knees, walking cycles, bat swings, trophy lifts)
  - Animated blinking eyes, moving pupils, tilting eyebrows, streaming tears, and real-time voice-synced mouth
  - Multi-character dramatic scenes (coach, teammates, opening doors, counting scoreboards, flying ball, golden plaque)
  - White torn-paper caption strip with bold black + crimson-red active words & tilted yellow sticky milestone tags
  - Alternating horizontal & vertical torn-paper page-wipe transitions + cold-pressed watercolor paper grain
  - Warm emotional piano + strings cinematic BGM mixed gently beneath the voiceover

Usage:
    python tools/puppet_reel/render_storybook_reel.py --work-dir <dir> [--preview-only] [--no-send]
"""
from __future__ import annotations

import argparse
import base64
import json
import math
import os
import shutil
import subprocess
import sys
import time
import wave
from pathlib import Path

import numpy as np
import requests
from dotenv import load_dotenv
from PIL import Image

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.puppet_reel.animate_puppet_reel import compute_audio_envelope  # noqa: E402
from tools.puppet_reel.slice_render_send import FPS, H, W, chunk_words, clean_word  # noqa: E402

TRANS_FRAMES = 10  # 0.33s crisp torn-paper page-wipe transition


def _find_browser_executable() -> str | None:
    for cand in [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        shutil.which("google-chrome"),
        shutil.which("chromium-browser"),
        shutil.which("chromium"),
        shutil.which("chrome"),
        shutil.which("msedge"),
    ]:
        if cand and os.path.exists(str(cand)):
            return str(cand)
    return None


def synthesize_emotional_bgm(duration_s: float, out_wav: Path, sr: int = 44100) -> Path:
    """Synthesize a warm, copyright-free emotional piano + soft cello strings cinematic score (Am -> F -> C -> G)."""
    total_n = int(math.ceil((duration_s + 1.0) * sr))
    mix = np.zeros(total_n, dtype=np.float32)

    # Emotional storytelling progression: Am (A2-E3-A3-C4-E4), F (F2-C3-F3-A3-C4), C (C3-G3-C4-E4-G4), G (G2-D3-G3-B3-D4)
    chords = [
        [110.00, 164.81, 220.00, 261.63, 329.63],  # Am
        [87.31,  130.81, 174.61, 220.00, 261.63],  # F
        [130.81, 196.00, 261.63, 329.63, 392.00],  # C
        [98.00,  146.83, 196.00, 246.94, 293.66],  # G
    ]
    bar_s = 2.65
    n_bars = int(math.ceil((duration_s + 0.5) / bar_s))

    for b in range(n_bars):
        chord = chords[b % len(chords)]
        t0 = b * bar_s
        i0 = int(t0 * sr)
        bar_n = min(int((bar_s + 0.8) * sr), total_n - i0)
        if bar_n <= 0:
            break
        tb = np.arange(bar_n, dtype=np.float32) / sr

        # Warm sustained cello/string pad (root + fifth + tenth) with slow bow attack/release
        pad_env = np.maximum(0.0, np.sin(np.clip(tb / (bar_s + 0.6), 0.0, 1.0) * math.pi)) ** 1.25
        pad = np.zeros(bar_n, dtype=np.float32)
        for f_hz, amp in [(chord[0], 0.34), (chord[1], 0.24), (chord[3], 0.18)]:
            vib = 1.0 + 0.0022 * np.sin(2.0 * math.pi * 4.6 * tb)
            phase = 2.0 * math.pi * f_hz * np.cumsum(vib) / sr
            pad += amp * (0.72 * np.sin(phase) + 0.20 * np.sin(2 * phase) + 0.08 * np.sin(3 * phase))
        # Gentle story-arc swell: soft in grief Act 1, swelling warmly from 65%..100% climax!
        swell = 0.72 + 0.42 * min(1.0, max(0.0, (t0 / max(duration_s, 1.0) - 0.45) / 0.45))
        mix[i0 : i0 + bar_n] += pad * pad_env * 0.30 * swell

        # Delicate felt-piano arpeggio notes inside each bar
        arp_notes = [chord[2], chord[3], chord[4], chord[3]]
        step_s = bar_s / len(arp_notes)
        for ni, nf in enumerate(arp_notes):
            ns = int((t0 + ni * step_s) * sr)
            nl = min(int(1.65 * sr), total_n - ns)
            if nl <= 0:
                continue
            tn = np.arange(nl, dtype=np.float32) / sr
            attack = np.minimum(1.0, tn / 0.018)
            decay = np.exp(-tn * 2.35)
            tone = (
                0.76 * np.sin(2 * math.pi * nf * tn)
                + 0.18 * np.sin(2 * math.pi * (nf * 2.0) * tn) * np.exp(-tn * 4.0)
                + 0.06 * np.sin(2 * math.pi * (nf * 3.0) * tn) * np.exp(-tn * 6.5)
            )
            mix[ns : ns + nl] += tone * attack * decay * 0.22 * swell

    # Simple warm hall reverb taps
    rev = mix.copy()
    for delay_ms, gain in [(95, 0.26), (190, 0.16), (310, 0.09)]:
        d = int(sr * delay_ms / 1000.0)
        if d < total_n:
            rev[d:] += mix[:-d] * gain

    peak = float(np.max(np.abs(rev))) or 1.0
    pcm = np.clip((rev / peak) * 0.85 * 32767.0, -32767, 32767).astype(np.int16)
    stereo = np.column_stack([pcm, pcm]).ravel()
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(stereo.tobytes())
    return out_wav


def _caption_state(sc: dict, t: float, dur: float) -> tuple[list[str], int]:
    words = sc.get("words") or []
    if not words:
        return [], 0
    chunks = chunk_words(words)
    ci = 0
    for j, ch in enumerate(chunks):
        if t >= ch[0][0] - 0.02:
            ci = j
    ch = chunks[ci]
    active = 0
    for j, w in enumerate(ch):
        nxt = ch[j + 1][0] if j + 1 < len(ch) else (chunks[ci + 1][0][0] if ci + 1 < len(chunks) else dur)
        if w[0] - 0.02 <= t < nxt:
            active = j
    labels = [clean_word(w[2]) for w in ch]
    return labels, active


def build_frame_payload(scenes: list[dict], env: list[float], start_frames: list[int], frame_counts: list[int], sc_idx: int, f_in_sc: int) -> dict:
    sc = scenes[sc_idx]
    dur = float(sc["dur"])
    t = f_in_sc / float(FPS)
    g_frame = start_frames[sc_idx] + f_in_sc
    amp = env[min(len(env) - 1, max(0, g_frame))]
    c_words, active_idx = _caption_state(sc, t, dur)

    payload = {
        "sceneIdx": sc_idx,
        "t": round(t, 4),
        "dur": dur,
        "voiceAmp": amp,
        "chunkWords": c_words,
        "activeWordIdx": active_idx,
        "inTransition": False,
        "transProg": 1.0,
        "prev": None,
    }
    if sc_idx > 0 and f_in_sc < TRANS_FRAMES:
        prev_idx = sc_idx - 1
        prev_sc = scenes[prev_idx]
        prev_dur = float(prev_sc["dur"])
        prev_t = max(0.0, (frame_counts[prev_idx] - 1) / float(FPS))
        prev_amp = env[min(len(env) - 1, max(0, g_frame - 1))]
        pw, pa = _caption_state(prev_sc, prev_t, prev_dur)
        payload["inTransition"] = True
        payload["transProg"] = round((f_in_sc + 1) / float(TRANS_FRAMES + 1), 4)
        payload["prev"] = {
            "sceneIdx": prev_idx,
            "t": round(prev_t, 4),
            "dur": prev_dur,
            "voiceAmp": prev_amp,
            "chunkWords": pw,
            "activeWordIdx": pa,
        }
    return payload


def main(argv=None) -> int:
    t0 = time.time()
    load_dotenv(REPO_ROOT / ".env")
    ap = argparse.ArgumentParser(description="Render 2D skeletal paper-storybook Reel via Headless Chrome.")
    ap.add_argument("--work-dir", required=True)
    ap.add_argument("--html", default=str(HERE / "storybook_canvas.html"))
    ap.add_argument("--preview-only", action="store_true")
    ap.add_argument("--no-send", action="store_true")
    args = ap.parse_args(argv)

    work_dir = Path(args.work_dir).resolve()
    tl = json.loads((work_dir / "timeline.json").read_text(encoding="utf-8"))
    scenes = tl["scenes"]
    wav_path = work_dir / "voice_track.wav"
    env = compute_audio_envelope(wav_path, fps=FPS)

    cum_t, prev_f = 0.0, 0
    frame_counts, start_frames = [], []
    for sc in scenes:
        start_frames.append(prev_f)
        cum_t += float(sc["dur"])
        cur_f = int(round(cum_t * FPS))
        frame_counts.append(max(1, cur_f - prev_f))
        prev_f = cur_f
    total_frames = sum(frame_counts)
    total_dur = total_frames / float(FPS)

    from playwright.sync_api import sync_playwright

    exe = _find_browser_executable()
    html_uri = Path(args.html).resolve().as_uri()

    with sync_playwright() as pw:
        launch_kw = {"headless": True, "args": ["--disable-gpu-vsync", "--hide-scrollbars"]}
        if exe:
            launch_kw["executable_path"] = exe
        browser = pw.chromium.launch(**launch_kw)
        page = browser.new_page(viewport={"width": W, "height": H}, device_scale_factor=1)
        page.goto(html_uri, wait_until="load")

        if args.preview_only:
            # Render 6 showcase moments: (0: 3AM heartbreak, 5: 8AM door open w/ coach, 7: cover drive, 11: 50 centuries sky point, 12: golden plaque, 13: trophy lift + young self)
            sample_specs = [(3, 0.45), (5, 0.55), (7, 0.44), (11, 0.78), (12, 0.55), (13, 0.75)]
            tiles = []
            for s_idx, frac in sample_specs:
                si = min(s_idx, len(scenes) - 1)
                fi = min(frame_counts[si] - 1, max(TRANS_FRAMES + 1, int(frame_counts[si] * frac)))
                pl = build_frame_payload(scenes, env, start_frames, frame_counts, si, fi)
                data_url = page.evaluate(
                    "pl => { window.renderMasterFrame(pl); return document.getElementById('stage').toDataURL('image/jpeg', 0.95); }",
                    pl,
                )
                raw_jpg = base64.b64decode(data_url.split(",", 1)[1])
                tmp_p = work_dir / f"_prev_{si}.jpg"
                tmp_p.write_bytes(raw_jpg)
                tiles.append(Image.open(tmp_p).convert("RGB"))
            grid = Image.new("RGB", (540 * 3, 960 * 2))
            for k, im in enumerate(tiles):
                r_i, c_i = divmod(k, 3)
                grid.paste(im.resize((540, 960), Image.LANCZOS), (c_i * 540, r_i * 960))
            out_prev = work_dir / "preview_6.jpg"
            grid.save(out_prev, quality=93)
            browser.close()
            print(f"PREVIEW READY in {time.time() - t0:.1f}s -> {out_prev}")
            return 0

        # 1. Synthesize emotional piano + cello BGM and mix cleanly beneath Charon voiceover!
        bgm_wav = work_dir / "bgm_piano_strings.wav"
        mixed_wav = work_dir / "voice_plus_bgm.wav"
        synthesize_emotional_bgm(total_dur, bgm_wav)
        subprocess.run(
            [
                "ffmpeg", "-y", "-loglevel", "error",
                "-i", str(wav_path),
                "-i", str(bgm_wav),
                "-filter_complex",
                "[0:a]volume=1.05[vo];[1:a]volume=0.14,afade=t=in:st=0:d=1.2,afade=t=out:st="
                + f"{max(1.0, total_dur - 1.8):.2f}:d=1.7[bg];[vo][bg]amix=inputs=2:duration=first:dropout_transition=0,alimiter=limit=0.95[aout]",
                "-map", "[aout]", "-ar", "48000", "-ac", "2", str(mixed_wav),
            ],
            check=True,
        )

        # 2. Stream all 30fps 1080x1920 frames directly from Headless Chrome Canvas into FFmpeg!
        vid_only = work_dir / "_storybook_video.mp4"
        ff = subprocess.Popen(
            [
                "ffmpeg", "-y", "-loglevel", "error",
                "-f", "image2pipe", "-vcodec", "mjpeg", "-r", str(FPS), "-i", "-",
                "-c:v", "libx264", "-preset", "fast", "-crf", "16",
                "-maxrate", "6800k", "-bufsize", "13600k",
                "-pix_fmt", "yuv420p", "-profile:v", "high", "-level", "4.1",
                str(vid_only),
            ],
            stdin=subprocess.PIPE,
        )

        rendered = 0
        for si in range(len(scenes)):
            nf = frame_counts[si]
            # Batch 15 frames per evaluate call to minimize IPC overhead (renders 1440 frames in ~25s!)
            for b0 in range(0, nf, 15):
                batch_payloads = [
                    build_frame_payload(scenes, env, start_frames, frame_counts, si, f_i)
                    for f_i in range(b0, min(nf, b0 + 15))
                ]
                b64_list = page.evaluate(
                    """pls => {
                        const cv = document.getElementById('stage');
                        const out = [];
                        for (const pl of pls) {
                            window.renderMasterFrame(pl);
                            out.push(cv.toDataURL('image/jpeg', 0.96).split(',')[1]);
                        }
                        return out;
                    }""",
                    batch_payloads,
                )
                for b64_jpg in b64_list:
                    ff.stdin.write(base64.b64decode(b64_jpg))
                    rendered += 1

        ff.stdin.close()
        if ff.wait() != 0:
            browser.close()
            raise RuntimeError("FFmpeg video encode failed")
        browser.close()

    out_mp4 = work_dir / "final_storybook_reel.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-loglevel", "error",
            "-i", str(vid_only), "-i", str(mixed_wav),
            "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
            "-shortest", "-movflags", "+faststart", str(out_mp4),
        ],
        check=True,
    )
    vid_only.unlink(missing_ok=True)
    print(f"STORYBOOK REEL DONE ({rendered} frames, {total_dur:.2f}s) in {time.time() - t0:.1f}s -> {out_mp4}")

    if not args.no_send:
        token = os.environ["TELEGRAM_BOT_TOKEN"]
        chat_id = os.environ["TELEGRAM_USER_ID"]
        cap = (
            f"🎬 2D ANIMATED STORYBOOK REEL — Virat Kohli (Ep 04)\n"
            f"{total_dur:.1f}s • Smooth Jointed Limbs + Blinking/Lip-Sync Face + Multi-Character Scenes + Torn-Paper Wipes & Emotional BGM"
        )
        with out_mp4.open("rb") as f:
            r = requests.post(
                f"https://api.telegram.org/bot{token}/sendVideo",
                data={
                    "chat_id": chat_id, "caption": cap, "supports_streaming": "true",
                    "width": W, "height": H, "duration": int(round(total_dur)),
                },
                files={"video": ("Jersey_Unfolded_04_Virat_Kohli_Storybook.mp4", f, "video/mp4")},
                timeout=240,
            )
        print("TELEGRAM:", r.status_code, r.json().get("ok"), r.json().get("description", ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
