"""v3 Photorealistic POV / Bodycam Reel Maker (100% free, $0 forever).

Upgrades over v2:
  - Photorealistic 35mm horror cinematography (9–10 fast cuts, ~2.5–3.5s each)
  - Live ticking Bodycam / CCTV HUD (REC dot, ticking seconds, viewfinder brackets)
  - RGB chromatic aberration + camera micro-shake on scare beats
  - Smooth cross-dissolve + whoosh SFX transitions between shots
  - Layered rain ambience + glass knock + landline phone ring + heartbeat + booms
  - Modern bold sans-serif karaoke captions with pop-in active word highlight
"""
from __future__ import annotations

import asyncio
import logging
import math
import os
import random
import re
import shutil
import struct
import subprocess
import tempfile
import wave
from dataclasses import dataclass

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFont

log = logging.getLogger("reel_v3")
W, H = 1080, 1920
FPS = 30
VOICE = "en-US-AndrewMultilingualNeural"

WHITE = (248, 250, 255)
YELLOW = (255, 214, 52)
RED = (238, 52, 68)
BLUE = (56, 152, 255)


@dataclass
class Shot:
    narration: str
    motion: str = "zoom_in"     # zoom_in | zoom_out | pan_right | pan_left | handheld | scare_shake
    sfx: str = ""               # boom | knock | ring | static | heartbeat | ""
    aberration: bool = False    # RGB chromatic split on horror beats
    flicker: str = ""           # "" | "dim" | "red"
    choice_a: str = ""
    choice_b: str = ""


GAS_STATION_STORY: list[Shot] = [
    Shot(
        narration="Three fourteen A M. Last gas station for forty miles.",
        motion="zoom_in",
        sfx="boom",
    ),
    Shot(
        narration="You're working the night shift alone. Rule one: never unlock the front door after midnight.",
        motion="handheld",
    ),
    Shot(
        narration="Then your security monitor flickers. Someone is standing motionless at Pump Four in the pouring rain.",
        motion="zoom_in",
        sfx="static",
        flicker="dim",
    ),
    Shot(
        narration="You look up through the glass. Pump Four is completely empty.",
        motion="pan_right",
        flicker="dim",
    ),
    Shot(
        narration="Two slow wet handprints slide down the outside of your glass door.",
        motion="scare_shake",
        sfx="knock",
        aberration=True,
    ),
    Shot(
        narration="The store phone starts ringing. Caller I D says: Pump Four.",
        motion="zoom_in",
        sfx="ring",
    ),
    Shot(
        narration="You answer. A whisper says: Why did you leave the back door unlocked?",
        motion="handheld",
        sfx="heartbeat",
        flicker="dim",
    ),
    Shot(
        narration="You spin around with your flashlight. The storeroom door is cracked open.",
        motion="zoom_in",
        sfx="boom",
    ),
    Shot(
        narration="Something is peeking around the metal shelf, staring straight at you.",
        motion="scare_shake",
        sfx="heartbeat",
        aberration=True,
        flicker="red",
    ),
    Shot(
        narration="What do you do? A: Sprint out the front door into the storm. Or B: Lock yourself inside the office. Comment A or B for Night Two.",
        motion="zoom_out",
        sfx="heartbeat",
        choice_a="RUN INTO THE STORM",
        choice_b="LOCK THE OFFICE DOOR",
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
        ["C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/arialbd.ttf",
         "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]
        if bold else
        ["C:/Windows/Fonts/consolab.ttf", "C:/Windows/Fonts/consola.ttf",
         "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"]
    )
    for p in paths:
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


FONT_CAP = _load_font(74, bold=True)
FONT_CAP_BIG = _load_font(82, bold=True)
FONT_MONO = _load_font(30, bold=False)
FONT_CHOICE_HDR = _load_font(62, bold=True)
FONT_CHOICE = _load_font(40, bold=True)
FONT_CTA = _load_font(32, bold=True)


def _prepare(img: Image.Image) -> Image.Image:
    img = img.convert("RGB")
    img = ImageEnhance.Contrast(img).enhance(1.08)
    img = ImageEnhance.Color(img).enhance(0.95)  # subtle cinematic film desaturation
    tw, th = 1240, 2204
    w, h = img.size
    ratio = tw / th
    if w / h > ratio:
        nw = int(h * ratio)
        img = img.crop(((w - nw) // 2, 0, (w + nw) // 2, h))
    else:
        nh = int(w / ratio)
        img = img.crop((0, (h - nh) // 2, w, (h + nh) // 2))
    return img.resize((tw, th), Image.Resampling.LANCZOS)


def generate_tts_with_timings(text: str, out_mp3: str, voice: str = VOICE) -> tuple[float, list[tuple[float, float, str]]]:
    import time
    import edge_tts

    voices = [voice, "en-US-ChristopherNeural", "en-US-GuyNeural"]
    words: list[tuple[float, float, str]] = []
    last_exc: Exception | None = None

    for attempt in range(4):
        v = voices[min(attempt, len(voices) - 1)]
        words = []

        async def _run() -> None:
            comm = edge_tts.Communicate(text, v, rate="+10%", pitch="-5Hz")
            with open(out_mp3, "wb") as f:
                async for chunk in comm.stream():
                    if chunk["type"] == "audio":
                        f.write(chunk["data"])
                    elif chunk["type"] == "WordBoundary":
                        st = chunk["offset"] / 10_000_000.0
                        dur = chunk["duration"] / 10_000_000.0
                        words.append((st, st + max(dur, 0.08), chunk["text"]))

        try:
            asyncio.run(_run())
            if os.path.exists(out_mp3) and os.path.getsize(out_mp3) > 500:
                break
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            log.warning("TTS attempt %d (%s) failed: %s", attempt + 1, v, exc)
            time.sleep(2 * (attempt + 1))
    else:
        raise RuntimeError(f"TTS failed after retries: {last_exc}") from last_exc

    err = subprocess.run([ffmpeg_exe(), "-i", out_mp3], capture_output=True, text=True).stderr
    m = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", err)
    dur = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else 2.5
    if not words:
        toks = text.split()
        step = dur / max(1, len(toks))
        words = [(i * step, (i + 1) * step, w) for i, w in enumerate(toks)]
    return dur, words


def generate_soundscape(path: str, total_s: float, cues: list[tuple[float, str]], cut_times: list[float], sr: int = 22050) -> None:
    """Realistic rain ambience (1-pole low-pass filtered noise) + sub-bass + whooshes + knock + phone ring + heartbeat."""
    n = int(total_s * sr)
    buf = [0.0] * n
    rng = random.Random(77)

    # Filtered rain + deep dark sub-bass atmosphere
    lp = 0.0
    for i in range(n):
        t = i / sr
        env = min(1.0, t / 0.4) * min(1.0, (total_s - t) / 0.5)
        white = rng.random() * 2 - 1
        lp = 0.86 * lp + 0.14 * white  # warm rain hiss
        drone = 0.075 * math.sin(2 * math.pi * 44 * t) + 0.055 * math.sin(2 * math.pi * 46.8 * t)
        buf[i] = (0.042 * lp + drone) * env

    # Subtle cinematic whoosh on every shot cut
    for ct in cut_times:
        s0 = max(0, int((ct - 0.12) * sr))
        length = int(0.28 * sr)
        wlp = 0.0
        for j in range(length):
            idx = s0 + j
            if idx < n:
                p = j / length
                wlp = 0.78 * wlp + 0.22 * (rng.random() * 2 - 1)
                buf[idx] += 0.14 * math.sin(math.pi * p) * wlp

    for cue_t, kind in cues:
        s0 = int(cue_t * sr)
        if kind == "boom":
            length = int(0.9 * sr)
            for j in range(length):
                idx = s0 + j
                if idx < n:
                    t = j / sr
                    freq = 85 * math.exp(-t * 3.8) + 30
                    buf[idx] += 0.50 * math.exp(-t * 4.2) * math.sin(2 * math.pi * freq * t)
        elif kind == "knock":
            for k in range(2):
                st = s0 + int(k * 0.42 * sr)
                length = int(0.18 * sr)
                for j in range(length):
                    idx = st + j
                    if idx < n:
                        t = j / sr
                        buf[idx] += 0.46 * math.exp(-t * 26) * math.sin(2 * math.pi * (120 - 40 * t) * t)
        elif kind == "ring":
            # Classic dual-tone landline telephone ring (440 Hz + 480 Hz pulsed at 20 Hz)
            for burst in (0.0, 0.95):
                st = s0 + int(burst * sr)
                length = int(0.55 * sr)
                for j in range(length):
                    idx = st + j
                    if idx < n:
                        t = j / sr
                        mod = 0.5 + 0.5 * math.sin(2 * math.pi * 20 * t)
                        tone = 0.5 * math.sin(2 * math.pi * 440 * t) + 0.5 * math.sin(2 * math.pi * 480 * t)
                        buf[idx] += 0.18 * mod * tone * math.sin(math.pi * j / length)
        elif kind == "static":
            length = int(0.35 * sr)
            for j in range(length):
                idx = s0 + j
                if idx < n:
                    buf[idx] += 0.14 * math.sin(math.pi * j / length) * (rng.random() * 2 - 1)
        elif kind == "heartbeat":
            for k in range(4):
                for off, amp in ((0.0, 0.44), (0.19, 0.28)):
                    st = s0 + int((k * 0.65 + off) * sr)
                    length = int(0.14 * sr)
                    for j in range(length):
                        idx = st + j
                        if idx < n:
                            t = j / sr
                            buf[idx] += amp * math.exp(-t * 24) * math.sin(2 * math.pi * 52 * t)

    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        raw = bytearray()
        for v in buf:
            raw += struct.pack("<h", int(max(-0.98, min(0.98, v)) * 32767))
        wf.writeframes(raw)


def _vignette_and_scanlines() -> Image.Image:
    mask = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(mask)
    for y in range(0, 280, 4):
        d.rectangle([0, y, W, y + 4], fill=(2, 4, 8, int(175 * (1 - y / 280))))
    for y in range(1180, H, 4):
        d.rectangle([0, y, W, y + 4], fill=(2, 4, 8, int(215 * ((y - 1180) / (H - 1180)) ** 1.15)))
    # Ultra-subtle CRT / bodycam horizontal scanlines
    for y in range(0, H, 6):
        d.line([(0, y), (W, y)], fill=(0, 0, 0, 18), width=1)
    # Corner bodycam viewfinder brackets
    c, L = (210, 220, 235, 130), 42
    for (x, y, dx, dy) in ((48, 86, 1, 1), (W - 48, 86, -1, 1), (48, H - 110, 1, -1), (W - 48, H - 110, -1, -1)):
        d.line([(x, y), (x + dx * L, y)], fill=c, width=3)
        d.line([(x, y), (x, y + dy * L)], fill=c, width=3)
    return mask


HUD_STATIC = _vignette_and_scanlines()


def _crop_motion(src: Image.Image, motion: str, p: float, frame_i: int) -> Image.Image:
    sw, sh = src.size
    ease = p * p * (3 - 2 * p)
    if motion == "zoom_in":
        scale = 1.0 + 0.12 * ease
        cx, cy = sw / 2, sh / 2
    elif motion == "zoom_out":
        scale = 1.12 - 0.11 * ease
        cx, cy = sw / 2, sh / 2
    elif motion == "pan_right":
        scale = 1.11
        cx, cy = sw / 2 - 42 + 84 * ease, sh / 2
    elif motion == "handheld":
        scale = 1.05 + 0.05 * ease
        cx = sw / 2 + 12 * math.sin(frame_i * 0.09) + 5 * math.cos(frame_i * 0.21)
        cy = sh / 2 + 9 * math.cos(frame_i * 0.11)
    else:  # scare_shake
        scale = 1.04 + 0.11 * ease
        cx = sw / 2 + 16 * math.sin(frame_i * 2.1) * math.cos(frame_i * 0.8)
        cy = sh / 2 + 11 * math.cos(frame_i * 2.5)
    cw, ch = sw / scale, sh / scale
    x1 = max(0, min(sw - cw, cx - cw / 2))
    y1 = max(0, min(sh - ch, cy - ch / 2))
    return src.crop((x1, y1, x1 + cw, y1 + ch)).resize((W, H), Image.Resampling.BILINEAR)


def _chromatic_aberration(img: Image.Image, shift: int = 8) -> Image.Image:
    r, g, b = img.split()
    r = ImageChops.offset(r, shift, 0)
    b = ImageChops.offset(b, -shift, 0)
    return Image.merge("RGB", (r, g, b))


def _group_words(words: list[tuple[float, float, str]]) -> list:
    chunks, i = [], 0
    while i < len(words):
        grp = words[i : i + 3]
        if len(grp) == 3 and sum(len(w[2]) for w in grp) > 15:
            grp = words[i : i + 2]
        chunks.append((grp[0][0], grp[-1][1], grp))
        i += len(grp)
    return chunks


def _draw_bodycam_hud(d: ImageDraw.ImageDraw, global_t: float, frame_i: int) -> None:
    sec = int(global_t) % 60
    mins = 14 + int(global_t) // 60
    # Blinking red REC dot
    if (frame_i // 15) % 2 == 0:
        d.ellipse([76, 108, 96, 128], fill=RED)
    d.text((108, 102), f"REC   03:{mins:02d}:{sec:02d}", font=FONT_MONO, fill=(235, 240, 248, 220))
    d.text((W - 320, 102), "CAM-04  NIGHT", font=FONT_MONO, fill=(190, 200, 218, 185))


def _draw_karaoke(d: ImageDraw.ImageDraw, chunks: list, t_local: float, y_center: int = 1360) -> None:
    active = None
    for cs, ce, grp in chunks:
        if cs - 0.05 <= t_local <= ce + 0.16:
            active = grp
            break
    if not active:
        return
    tokens = [w[2].upper() for w in active]
    fonts = [FONT_CAP_BIG if (ws - 0.04 <= t_local <= we + 0.08) else FONT_CAP for ws, we, _ in active]
    widths = [d.textlength(tok, font=f) for tok, f in zip(tokens, fonts)]
    space = 22
    total_w = sum(widths) + space * (len(tokens) - 1)
    x = (W - total_w) / 2
    for (ws, we, _), tok, f, tw in zip(active, tokens, fonts, widths):
        is_now = ws - 0.04 <= t_local <= we + 0.08
        y = y_center - (12 if is_now else 0)
        color = YELLOW if is_now else WHITE
        for ox, oy in ((-4, -4), (4, -4), (-4, 4), (4, 4), (0, 7)):
            d.text((x + ox, y + oy), tok, font=f, fill=(0, 0, 0))
        d.text((x, y), tok, font=f, fill=color)
        x += tw + space


def _draw_choice_overlay(d: ImageDraw.ImageDraw, shot: Shot, frame_i: int) -> None:
    d.rectangle([0, 440, W, 1240], fill=(6, 9, 15, 170))
    hdr = "WHAT DO YOU DO?"
    d.text(((W - d.textlength(hdr, font=FONT_CHOICE_HDR)) / 2, 500), hdr, font=FONT_CHOICE_HDR, fill=WHITE)
    pulse = int(7 * math.sin(frame_i * 0.22))
    for letter, label, col, cy, pad in (
        ("A", shot.choice_a, BLUE, 665, pulse),
        ("B", shot.choice_b, RED, 865, -pulse),
    ):
        d.rounded_rectangle([84 - pad // 2, cy, W - 84 + pad // 2, cy + 150],
                            radius=24, fill=(14, 18, 28, 235), outline=col, width=5)
        d.ellipse([120, cy + 33, 204, cy + 117], fill=col)
        d.text((147, cy + 48), letter, font=FONT_CHOICE, fill=WHITE)
        d.text((236, cy + 50), label, font=FONT_CHOICE, fill=WHITE)
    cta = "COMMENT A OR B FOR NIGHT 2"
    d.text(((W - d.textlength(cta, font=FONT_CTA)) / 2, 1085), cta, font=FONT_CTA, fill=YELLOW)


def render_v3(story: list[Shot], image_paths: list[str], out_mp4: str, voice: str = VOICE) -> str:
    ff = ffmpeg_exe()
    images = [_prepare(Image.open(p)) for p in image_paths]

    with tempfile.TemporaryDirectory() as tmp:
        meta, cues, cut_times = [], [], []
        t_cur = 0.0
        for i, shot in enumerate(story):
            mp3 = os.path.join(tmp, f"s{i}.mp3")
            dur, words = generate_tts_with_timings(shot.narration, mp3, voice=voice)
            pad = 0.55 if shot.choice_a else 0.12
            shot_dur = max(1.6, dur + pad)
            meta.append((mp3, shot_dur, _group_words(words)))
            if i > 0:
                cut_times.append(t_cur)
            if shot.sfx:
                cues.append((t_cur + 0.05, shot.sfx))
            t_cur += shot_dur
        total_s = t_cur
        log.info("v3 total duration: %.1fs across %d fast-cut shots", total_s, len(story))

        wavs = []
        for i, (mp3, shot_dur, _) in enumerate(meta):
            wav = os.path.join(tmp, f"v{i}.wav")
            subprocess.run([ff, "-y", "-v", "error", "-i", mp3,
                            "-af", f"apad=whole_dur={shot_dur:.3f}",
                            "-ar", "44100", "-ac", "2", wav], check=True)
            wavs.append(wav)
        clist = os.path.join(tmp, "c.txt")
        with open(clist, "w", encoding="utf-8") as f:
            for w in wavs:
                f.write(f"file '{w.replace(os.sep, '/')}'\n")
        voice_wav = os.path.join(tmp, "voice.wav")
        subprocess.run([ff, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", clist,
                        "-c:a", "pcm_s16le", voice_wav], check=True)

        bed_wav = os.path.join(tmp, "bed.wav")
        generate_soundscape(bed_wav, total_s, cues, cut_times)

        cmd = [
            ff, "-y", "-v", "error",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
            "-i", voice_wav, "-i", bed_wav,
            "-filter_complex", "[1:a]volume=1.18[v];[2:a]volume=0.82[b];[v][b]amix=inputs=2:duration=first[a]",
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
        prev_last: Image.Image | None = None
        for idx, (shot, base_img, (_, shot_dur, chunks)) in enumerate(zip(story, images, meta)):
            n_frames = max(1, int(round(shot_dur * FPS)))
            last_rgb = None
            for fi in range(n_frames):
                p = fi / n_frames
                t_local = fi / FPS
                rgb = _crop_motion(base_img, shot.motion, p, frame_i)
                # Chromatic aberration on horror impact beats
                if shot.aberration and (fi < 14 or fi % 17 < 4):
                    rgb = _chromatic_aberration(rgb, shift=9)
                # Smooth 4-frame cross-dissolve from previous shot
                if prev_last is not None and fi < 4:
                    rgb = Image.blend(prev_last, rgb, (fi + 1) / 5.0)
                last_rgb = rgb

                frame = rgb.convert("RGBA")
                ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
                d = ImageDraw.Draw(ov)

                if shot.flicker == "red":
                    d.rectangle([0, 0, W, H], fill=(210, 18, 32, int(45 + 35 * math.sin(frame_i * 0.5))))
                elif shot.flicker == "dim" and (frame_i % 19) in (0, 1):
                    d.rectangle([0, 0, W, H], fill=(0, 0, 0, 75))

                _draw_bodycam_hud(d, frame_i / FPS, frame_i)
                if shot.choice_a and shot.choice_b:
                    _draw_choice_overlay(d, shot, frame_i)

                frame = Image.alpha_composite(frame, HUD_STATIC)
                frame = Image.alpha_composite(frame, ov)

                cd = ImageDraw.Draw(frame)
                _draw_karaoke(cd, chunks, t_local, y_center=1430 if shot.choice_a else 1350)

                proc.stdin.write(frame.convert("RGB").tobytes())
                frame_i += 1
            prev_last = last_rgb

        proc.stdin.close()
        rc = proc.wait()
        if rc != 0:
            raise RuntimeError(f"ffmpeg exited with code {rc}")
    return out_mp4
