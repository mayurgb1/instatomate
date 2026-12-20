"""v2 Cinematic 100% Free Reel Maker (0 AI video credits, $0 forever).

Pipeline:
  1. Visuals:  Consistent dark graphic-novel illustrations fetched free from
               image.pollinations.ai (no API key, no credits) in parallel.
  2. Voice:    Free Microsoft neural voice via edge-tts with exact WordBoundary
               timestamps for punchy word-by-word highlighted captions.
  3. Motion:   Smooth Ken Burns zoom/pan, impact camera shake, red emergency
               flicker, atmospheric dust particles, flash cuts, sleek A/B UI.
  4. Audio:    Original Python-synthesized cinematic dark drone + risers +
               elevator ding + static crackle + impact booms + heartbeat.
  5. Encode:   ffmpeg H.264/AAC 1080x1920 30fps +faststart (Instagram-ready).

Usage:
  python -m src.reel_maker_v2 [output.mp4]
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import io
import logging
import math
import os
import random
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import urllib.parse
import wave
from dataclasses import dataclass

import requests
from PIL import Image, ImageDraw, ImageEnhance, ImageFont

log = logging.getLogger("reel_v2")
W, H = 1080, 1920
FPS = 30
VOICE = "en-US-AndrewMultilingualNeural"

STYLE_SUFFIX = (
    ", dark atmospheric graphic novel illustration, moody cinematic teal and crimson lighting, "
    "high contrast, detailed shadows, sharp focus, vertical 9:16 composition, no text, no watermark"
)

WHITE = (248, 250, 255)
YELLOW = (255, 214, 48)
RED = (238, 58, 72)
BLUE = (58, 152, 255)
DARK = (10, 13, 20)


@dataclass
class Scene:
    prompt: str
    narration: str
    motion: str = "zoom_in"     # zoom_in | zoom_out | pan_right | pan_left | shake_zoom
    sfx: str = ""               # boom | ding | static | heartbeat | riser
    flicker: str = ""           # "" | "red" | "dim"
    badge: str = ""             # optional top-left stamp e.g. "NIGHT 1 • 3:12 AM"
    choice_a: str = ""
    choice_b: str = ""
    seed: int = 101


ELEVATOR_STORY: list[Scene] = [
    Scene(
        prompt="lone night-shift security guard standing in front of an old brass elevator in a huge empty dark marble lobby at night",
        narration="You took a night shift security job for ten thousand dollars a week. Only one rule.",
        motion="zoom_in",
        sfx="boom",
        badge="NIGHT 1  •  3:00 AM",
        seed=401,
    ),
    Scene(
        prompt="dramatic close-up of a tarnished vintage brass elevator button panel in dim light, one scratched glowing red button at the bottom",
        narration="Never press floor minus thirteen. Even if the elevator stops there on its own.",
        motion="zoom_in",
        sfx="riser",
        flicker="dim",
        badge="RULE #1",
        seed=402,
    ),
    Scene(
        prompt="inside a cramped steel elevator bathed in pulsing red emergency alarm light, ominous shadows reflecting on metallic doors",
        narration="At three twelve A M, the power dies. The lights flash red. The floor counter drops past zero.",
        motion="shake_zoom",
        sfx="boom",
        flicker="red",
        badge="3:12 AM  •  FLOOR -13",
        seed=403,
    ),
    Scene(
        prompt="elevator doors opening onto an endless dark concrete underground hallway lit by flickering buzzing yellow fluorescent lights and puddles on the floor",
        narration="Ding. The doors slide open. An endless hallway stretches into buzzing yellow light.",
        motion="zoom_in",
        sfx="ding",
        flicker="dim",
        badge="FLOOR -13",
        seed=404,
    ),
    Scene(
        prompt="close-up of a security guard gloved hand holding a glowing black walkie talkie in a dark elevator, distant shadowy silhouette standing far down a misty hallway",
        narration="Your walkie talkie crackles. Your own voice whispers: Do not step out. I am still down here.",
        motion="pan_right",
        sfx="static",
        badge="SIGNAL DETECTED",
        seed=405,
    ),
    Scene(
        prompt="terrifying tall dark shadow figure with faint glowing eyes sprinting fast down a flickering red-lit hallway toward closing elevator doors, motion blur",
        narration="The doors begin to close. And the figure starts sprinting straight at you.",
        motion="shake_zoom",
        sfx="heartbeat",
        flicker="red",
        badge="DOORS CLOSING",
        seed=406,
    ),
    Scene(
        prompt="eerie view from inside closing steel elevator doors looking out at a dark misty hallway, dramatic rim lighting",
        narration="What do you do? A: Mash close door and lock it out. Or B: Step into the hall and face your own voice. Comment A or B for Night Two.",
        motion="zoom_out",
        sfx="heartbeat",
        badge="WHAT DO YOU DO?",
        choice_a="MASH CLOSE DOOR",
        choice_b="STEP INTO THE HALL",
        seed=407,
    ),
]


def ffmpeg_exe() -> str:
    sys_ff = shutil.which("ffmpeg")
    if sys_ff:
        return sys_ff
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def _load_font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
    paths = (
        ["C:/Windows/Fonts/impact.ttf", "C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/segoeuib.ttf",
         "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]
        if bold else
        ["C:/Windows/Fonts/arial.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]
    )
    for p in paths:
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


FONT_CAP = _load_font(86, bold=True)
FONT_BADGE = _load_font(36, bold=True)
FONT_CHOICE_HDR = _load_font(68, bold=True)
FONT_CHOICE = _load_font(44, bold=True)
FONT_SUB = _load_font(34, bold=True)


# ------------------------------------------------------------------ 1. Free art
def _prepare_image(img: Image.Image) -> Image.Image:
    img = img.convert("RGB")
    img = ImageEnhance.Contrast(img).enhance(1.12)
    img = ImageEnhance.Color(img).enhance(1.06)
    # Center-crop to 9:16 then oversize slightly (1240x2204) for smooth Ken Burns motion
    tw, th = 1240, 2204
    w, h = img.size
    target_ratio = tw / th
    if w / h > target_ratio:
        nw = int(h * target_ratio)
        img = img.crop(((w - nw) // 2, 0, (w + nw) // 2, h))
    else:
        nh = int(w / target_ratio)
        img = img.crop((0, (h - nh) // 2, w, (h + nh) // 2))
    return img.resize((tw, th), Image.Resampling.LANCZOS)


def fetch_image(scene: Scene, idx: int) -> Image.Image:
    """Fetch a 9:16 illustration using free Cloudflare Workers AI or Hugging Face Inference API."""
    full_prompt = scene.prompt + STYLE_SUFFIX
    cf_acc = os.environ.get("CF_ACCOUNT_ID", "").strip()
    cf_tok = os.environ.get("CF_API_TOKEN", "").strip()
    hf_tok = os.environ.get("HF_TOKEN", "").strip()

    if cf_acc and cf_tok:
        r = requests.post(
            f"https://api.cloudflare.com/client/v4/accounts/{cf_acc}/ai/run/@cf/black-forest-labs/flux-1-schnell",
            headers={"Authorization": f"Bearer {cf_tok}"},
            json={"prompt": full_prompt, "steps": 4},
            timeout=90,
        )
        r.raise_for_status()
        import base64
        b64 = r.json()["result"]["image"]
        return _prepare_image(Image.open(io.BytesIO(base64.b64decode(b64))))

    if hf_tok:
        r = requests.post(
            "https://router.huggingface.co/hf-inference/models/black-forest-labs/FLUX.1-schnell",
            headers={"Authorization": f"Bearer {hf_tok}"},
            json={"inputs": full_prompt},
            timeout=120,
        )
        r.raise_for_status()
        return _prepare_image(Image.open(io.BytesIO(r.content)))

    raise RuntimeError(
        "No free image backend configured. Set CF_ACCOUNT_ID + CF_API_TOKEN (Cloudflare Workers AI free tier) "
        "or HF_TOKEN (Hugging Face free tier), or pass local image_paths to render_v2()."
    )


# ------------------------------------------------------------------ 2. TTS + Word Timings
def generate_tts_with_timings(text: str, out_mp3: str, voice: str = VOICE) -> tuple[float, list[tuple[float, float, str]]]:
    """Return (duration_s, [(start_s, end_s, word), ...]) via free edge-tts."""
    import edge_tts

    words: list[tuple[float, float, str]] = []

    async def _run() -> None:
        comm = edge_tts.Communicate(text, voice, rate="+8%", pitch="-4Hz")
        with open(out_mp3, "wb") as f:
            async for chunk in comm.stream():
                if chunk["type"] == "audio":
                    f.write(chunk["data"])
                elif chunk["type"] == "WordBoundary":
                    st = chunk["offset"] / 10_000_000.0
                    dur = chunk["duration"] / 10_000_000.0
                    words.append((st, st + max(dur, 0.08), chunk["text"]))

    asyncio.run(_run())
    dur = probe_duration(out_mp3)
    if not words:
        # Fallback: evenly distribute words across duration
        toks = text.split()
        step = dur / max(1, len(toks))
        words = [(i * step, (i + 1) * step, w) for i, w in enumerate(toks)]
    return dur, words


def probe_duration(path: str) -> float:
    err = subprocess.run([ffmpeg_exe(), "-i", path], capture_output=True, text=True).stderr
    m = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", err)
    return int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else 3.0


# ------------------------------------------------------------------ 3. Sound Design
def generate_cinematic_bed(path: str, total_s: float, cues: list[tuple[float, str]], sr: int = 22050) -> None:
    """Original sub-bass thriller drone + risers + ding + static + booms + heartbeat."""
    n = int(total_s * sr)
    buf = [0.0] * n
    rng = random.Random(42)

    # Dark cinematic tension drone (slowly rising harmonic tension)
    for i in range(n):
        t = i / sr
        env = min(1.0, t / 0.5) * min(1.0, (total_s - t) / 0.6)
        rise = 1.0 + 0.35 * (t / max(1.0, total_s))
        w = (
            0.09 * math.sin(2 * math.pi * 48 * t)
            + 0.07 * math.sin(2 * math.pi * 51.5 * t)
            + 0.03 * math.sin(2 * math.pi * 96 * t + 0.6 * math.sin(2 * math.pi * 0.4 * t))
        )
        buf[i] = w * env * rise

    for cue_t, kind in cues:
        s0 = int(cue_t * sr)
        if kind == "boom":
            length = int(0.85 * sr)
            for j in range(length):
                idx = s0 + j
                if idx < n:
                    t = j / sr
                    freq = 90 * math.exp(-t * 3.5) + 32
                    buf[idx] += 0.52 * math.exp(-t * 4.5) * math.sin(2 * math.pi * freq * t)
        elif kind == "ding":
            length = int(1.1 * sr)
            for j in range(length):
                idx = s0 + j
                if idx < n:
                    t = j / sr
                    val = 0.28 * math.sin(2 * math.pi * 1175 * t) + 0.14 * math.sin(2 * math.pi * 2350 * t)
                    buf[idx] += val * math.exp(-t * 3.2)
        elif kind == "static":
            length = int(0.45 * sr)
            for j in range(length):
                idx = s0 + j
                if idx < n:
                    env = math.sin(math.pi * j / length)
                    buf[idx] += 0.16 * env * (rng.random() * 2 - 1)
        elif kind == "riser":
            length = int(2.4 * sr)
            for j in range(length):
                idx = s0 + j
                if idx < n:
                    p = j / length
                    freq = 65 + 220 * (p ** 2)
                    buf[idx] += 0.15 * (p ** 1.5) * math.sin(2 * math.pi * freq * (j / sr))
        elif kind == "heartbeat":
            for k in range(4):
                for off, amp in ((0.0, 0.42), (0.20, 0.26)):
                    st = s0 + int((k * 0.72 + off) * sr)
                    length = int(0.14 * sr)
                    for j in range(length):
                        idx = st + j
                        if idx < n:
                            t = j / sr
                            buf[idx] += amp * math.exp(-t * 24) * math.sin(2 * math.pi * 55 * t)

    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        raw = bytearray()
        for v in buf:
            raw += struct.pack("<h", int(max(-0.98, min(0.98, v)) * 32767))
        wf.writeframes(raw)


# ------------------------------------------------------------------ 4. Frame Compositor
def _vignette_mask() -> Image.Image:
    """Pre-rendered radial vignette + bottom gradient so captions pop cleanly."""
    mask = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(mask)
    # Top subtle dark gradient for badge legibility
    for y in range(0, 320, 4):
        a = int(175 * (1 - y / 320))
        d.rectangle([0, y, W, y + 4], fill=(4, 6, 12, a))
    # Bottom rich gradient for crisp caption contrast
    for y in range(1180, H, 4):
        a = int(215 * ((y - 1180) / (H - 1180)) ** 1.2)
        d.rectangle([0, y, W, y + 4], fill=(4, 6, 12, a))
    return mask


VIGNETTE = _vignette_mask()
DUST = [(random.Random(i).randint(0, W), random.Random(i + 99).randint(0, H),
         random.Random(i + 199).uniform(0.4, 1.8), random.Random(i + 299).randint(2, 5))
        for i in range(45)]


def _crop_motion(src: Image.Image, motion: str, p: float, frame_i: int) -> Image.Image:
    sw, sh = src.size  # 1240 x 2204
    # Smooth ease-in-out
    ease = p * p * (3 - 2 * p)
    if motion == "zoom_in":
        scale = 1.0 + 0.13 * ease
        cx, cy = sw / 2, sh / 2
    elif motion == "zoom_out":
        scale = 1.13 - 0.12 * ease
        cx, cy = sw / 2, sh / 2
    elif motion == "pan_right":
        scale = 1.12
        cx = sw / 2 - 48 + 96 * ease
        cy = sh / 2
    elif motion == "pan_left":
        scale = 1.12
        cx = sw / 2 + 48 - 96 * ease
        cy = sh / 2
    else:  # shake_zoom
        scale = 1.04 + 0.12 * ease
        shake = 12 * math.sin(frame_i * 1.9) * math.cos(frame_i * 0.7)
        cx = sw / 2 + shake
        cy = sh / 2 + 9 * math.cos(frame_i * 2.3)

    cw, ch = sw / scale, sh / scale
    x1 = max(0, min(sw - cw, cx - cw / 2))
    y1 = max(0, min(sh - ch, cy - ch / 2))
    cropped = src.crop((x1, y1, x1 + cw, y1 + ch))
    return cropped.resize((W, H), Image.Resampling.BILINEAR)


def _group_words(words: list[tuple[float, float, str]]) -> list[tuple[float, float, list[tuple[float, float, str]]]]:
    """Group word timings into snappy 2-3 word chunks for viral karaoke subtitles."""
    chunks = []
    i = 0
    while i < len(words):
        grp = words[i : i + 3]
        if len(grp) == 3 and sum(len(w[2]) for w in grp) > 16:
            grp = words[i : i + 2]
        chunks.append((grp[0][0], grp[-1][1], grp))
        i += len(grp)
    return chunks


def _draw_karaoke(d: ImageDraw.ImageDraw, chunks: list, t_local: float, y_center: int = 1380) -> None:
    active_chunk = None
    for c_start, c_end, grp in chunks:
        if c_start - 0.05 <= t_local <= c_end + 0.18:
            active_chunk = grp
            break
    if not active_chunk:
        return

    # Measure total width to center the chunk
    tokens = [w[2].upper() for w in active_chunk]
    widths = [d.textlength(tok, font=FONT_CAP) for tok in tokens]
    space = 24
    total_w = sum(widths) + space * (len(tokens) - 1)
    x = (W - total_w) / 2
    for (ws, we, _), tok, tw in zip(active_chunk, tokens, widths):
        is_now = ws - 0.04 <= t_local <= we + 0.08
        color = YELLOW if is_now else WHITE
        y = y_center - (10 if is_now else 0)
        # Bold black drop-shadow + stroke
        for ox, oy in ((-5, -5), (5, -5), (-5, 5), (5, 5), (0, 8)):
            d.text((x + ox, y + oy), tok, font=FONT_CAP, fill=(0, 0, 0))
        d.text((x, y), tok, font=FONT_CAP, fill=color)
        x += tw + space


def _draw_choice_overlay(d: ImageDraw.ImageDraw, scene: Scene, frame_i: int) -> None:
    # Darken center slightly so A/B cards pop
    d.rectangle([0, 420, W, 1280], fill=(8, 11, 18, 165))
    hdr = "WHAT DO YOU DO?"
    hw = d.textlength(hdr, font=FONT_CHOICE_HDR)
    d.text(((W - hw) / 2, 500), hdr, font=FONT_CHOICE_HDR, fill=WHITE)

    pulse = int(8 * math.sin(frame_i * 0.22))
    for letter, label, col, cy, pad in (
        ("A", scene.choice_a, BLUE, 670, pulse),
        ("B", scene.choice_b, RED, 880, -pulse),
    ):
        d.rounded_rectangle([88 - pad // 2, cy, W - 88 + pad // 2, cy + 160],
                            radius=28, fill=(18, 24, 38, 235), outline=col, width=6)
        d.ellipse([126, cy + 36, 214, cy + 124], fill=col)
        d.text((155, cy + 52), letter, font=FONT_CHOICE, fill=WHITE)
        d.text((248, cy + 54), label, font=FONT_CHOICE, fill=WHITE)

    cta = "COMMENT A OR B FOR NIGHT 2"
    cw = d.textlength(cta, font=FONT_SUB)
    d.text(((W - cw) / 2, 1105), cta, font=FONT_SUB, fill=YELLOW)


def render_v2(story: list[Scene], out_mp4: str, voice: str = VOICE,
              image_paths: list[str] | None = None) -> str:
    ff = ffmpeg_exe()
    if image_paths:
        log.info("loading %d local scene illustrations...", len(image_paths))
        images = [_prepare_image(Image.open(p)) for p in image_paths]
    else:
        log.info("fetching %d illustrated scenes in parallel...", len(story))
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
            futs = [ex.submit(fetch_image, sc, i) for i, sc in enumerate(story)]
            images = [f.result() for f in futs]

    with tempfile.TemporaryDirectory() as tmp:
        # 1. TTS + exact word timings
        beat_meta: list[tuple[str, float, list]] = []
        cues: list[tuple[float, str]] = []
        t_cur = 0.0
        for i, sc in enumerate(story):
            mp3 = os.path.join(tmp, f"s{i}.mp3")
            dur, words = generate_tts_with_timings(sc.narration, mp3, voice=voice)
            # Tight viral pacing — barely any pause between cuts!
            pad = 0.6 if sc.choice_a else 0.18
            beat_dur = max(1.8, dur + pad)
            beat_meta.append((mp3, beat_dur, _group_words(words)))
            if sc.sfx:
                cues.append((t_cur + 0.05, sc.sfx))
            t_cur += beat_dur
        total_s = t_cur
        log.info("total v2 duration: %.1fs across %d scenes", total_s, len(story))

        # 2. Concatenate voiceover
        wavs = []
        for i, (mp3, beat_dur, _) in enumerate(beat_meta):
            wav = os.path.join(tmp, f"v{i}.wav")
            subprocess.run([ff, "-y", "-v", "error", "-i", mp3,
                            "-af", f"apad=whole_dur={beat_dur:.3f}",
                            "-ar", "44100", "-ac", "2", wav], check=True)
            wavs.append(wav)
        clist = os.path.join(tmp, "c.txt")
        with open(clist, "w", encoding="utf-8") as f:
            for w in wavs:
                f.write(f"file '{w.replace(os.sep, '/')}'\n")
        voice_wav = os.path.join(tmp, "voice.wav")
        subprocess.run([ff, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", clist,
                        "-c:a", "pcm_s16le", voice_wav], check=True)

        # 3. Cinematic SFX & drone bed
        bed_wav = os.path.join(tmp, "bed.wav")
        generate_cinematic_bed(bed_wav, total_s, cues)

        # 4. Stream frames straight into ffmpeg
        cmd = [
            ff, "-y", "-v", "error",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
            "-i", voice_wav, "-i", bed_wav,
            "-filter_complex", "[1:a]volume=1.15[v];[2:a]volume=0.80[b];[v][b]amix=inputs=2:duration=first[a]",
            "-map", "0:v", "-map", "[a]",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-maxrate", "2500k", "-bufsize", "5000k",
            "-profile:v", "high", "-level", "4.0", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
            "-movflags", "+faststart",
            out_mp4,
        ]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
        assert proc.stdin is not None

        frame_i = 0
        for sc_idx, (sc, base_img, (_, beat_dur, chunks)) in enumerate(zip(story, images, beat_meta)):
            n_frames = max(1, int(round(beat_dur * FPS)))
            for fi in range(n_frames):
                p = fi / n_frames
                t_local = fi / FPS
                frame = _crop_motion(base_img, sc.motion, p, frame_i).convert("RGBA")
                ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
                d = ImageDraw.Draw(ov)

                # Red emergency flicker or dim fluorescent flicker
                if sc.flicker == "red":
                    alpha = int(55 + 45 * math.sin(frame_i * 0.45))
                    d.rectangle([0, 0, W, H], fill=(220, 20, 35, alpha))
                elif sc.flicker == "dim" and (frame_i % 23) in (0, 1):
                    d.rectangle([0, 0, W, H], fill=(0, 0, 0, 70))

                # Subtle floating atmospheric dust motes
                for dx0, dy0, spd, rad in DUST:
                    dx = int((dx0 + frame_i * spd * 0.6) % W)
                    dy = int((dy0 - frame_i * spd * 1.1) % H)
                    d.ellipse([dx, dy, dx + rad, dy + rad], fill=(255, 255, 255, 45))

                # Crisp flash-cut transition on first 3 frames of scenes 1..N
                if sc_idx > 0 and fi < 3:
                    d.rectangle([0, 0, W, H], fill=(255, 255, 255, int(110 * (1 - fi / 3))))

                # Top badge pill
                if sc.badge:
                    bw = int(d.textlength(sc.badge, font=FONT_BADGE)) + 56
                    d.rounded_rectangle([64, 110, 64 + bw, 174], radius=16,
                                        fill=(12, 16, 28, 210), outline=RED, width=3)
                    d.text((92, 122), sc.badge, font=FONT_BADGE, fill=WHITE)

                # Interactive A/B choice overlay on final scene
                if sc.choice_a and sc.choice_b:
                    _draw_choice_overlay(d, sc, frame_i)

                frame = Image.alpha_composite(frame, VIGNETTE)
                frame = Image.alpha_composite(frame, ov)

                # Draw synced karaoke captions on top of everything
                cd = ImageDraw.Draw(frame)
                _draw_karaoke(cd, chunks, t_local, y_center=1440 if sc.choice_a else 1350)

                proc.stdin.write(frame.convert("RGB").tobytes())
                frame_i += 1

        proc.stdin.close()
        rc = proc.wait()
        if rc != 0:
            raise RuntimeError(f"ffmpeg exited with code {rc}")
    return out_mp4


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    out = sys.argv[1] if len(sys.argv) > 1 else "prototype_v2.mp4"
    render_v2(ELEVATOR_STORY, out)
    log.info("rendered %s (%.2f MB)", out, os.path.getsize(out) / 1_048_576)
    return 0


if __name__ == "__main__":
    sys.exit(main())
