"""100% free, code-rendered stickman thriller / 'what would you do?' Reel maker.

Zero AI video credits:
  - Script:   Gemini 2.5 Flash free tier (optional; falls back to built-in template)
  - Visuals:  Pillow (1080x1920 dark atmospheric frames, stickman, phone UI, HUD, A/B screen)
  - Voice:    edge-tts (free Microsoft neural narrator voice, no API key needed)
  - Audio:    pure-Python ambient horror drone + heartbeat/buzz/knock SFX (100% original)
  - Encode:   ffmpeg H.264/AAC +faststart (uses system ffmpeg or imageio-ffmpeg)

Usage:
  python -m src.reel_maker [output.mp4]
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import textwrap
import wave
from dataclasses import dataclass, field

from PIL import Image, ImageDraw, ImageFont

log = logging.getLogger("reel_maker")
W, H = 1080, 1920
FPS = 30
VOICE = "en-US-ChristopherNeural"

# Palette – dark atmospheric thriller matching high-retention stickman reels
BG = (10, 13, 22)
BG_DEEP = (6, 8, 14)
WALL = (18, 23, 38)
ACCENT_RED = (232, 62, 74)
ACCENT_BLUE = (64, 156, 255)
ACCENT_YELLOW = (255, 214, 64)
WHITE = (242, 245, 250)
MUTED = (130, 142, 168)
CARD = (22, 28, 46)
BUBBLE_IN = (34, 42, 64)
BUBBLE_OUT = (38, 118, 236)


@dataclass
class Beat:
    scene: str                      # "phone" | "room" | "hallway" | "choice"
    clock: str                      # "2:14 AM"
    narration: str                  # spoken by edge-tts
    caption: str                    # short big bottom caption (uppercase punchy words)
    messages: list[tuple[str, str]] = field(default_factory=list)  # ("in"|"out", text)
    badge: str = ""                 # e.g. "RULE #3" or "KNOCK... KNOCK..."
    sfx: str = ""                   # "buzz" | "knock" | "heartbeat" | ""
    choice_a: str = ""
    choice_b: str = ""
    battery: int = 14
    day: int = 3
    population: int = 1


SAMPLE_STORY: list[Beat] = [
    Beat(
        scene="phone",
        clock="2:14 AM",
        day=3,
        battery=14,
        sfx="buzz",
        narration="Day three. Two fourteen A M. Your phone buzzes in the dark.",
        caption="PHONE BUZZES",
        messages=[
            ("in", "Don't look at your hallway window."),
            ("in", "Do NOT turn on the light."),
        ],
    ),
    Beat(
        scene="phone",
        clock="2:14 AM",
        day=3,
        battery=13,
        narration="You check who sent it. Unknown number. Last seen... three minutes ago.",
        caption="UNKNOWN NUMBER",
        messages=[
            ("in", "Don't look at your hallway window."),
            ("in", "Do NOT turn on the light."),
            ("out", "Who is this?"),
            ("in", "Someone watching the door."),
        ],
    ),
    Beat(
        scene="room",
        clock="2:15 AM",
        day=3,
        battery=13,
        badge="RULE #3",
        sfx="knock",
        narration="Then three slow knocks hit your bedroom door. A voice whispers your name. It sounds just like your dad.",
        caption="SOMEONE KNOCKS",
    ),
    Beat(
        scene="hallway",
        clock="2:15 AM",
        day=3,
        battery=12,
        sfx="heartbeat",
        narration="Your phone lights up one more time. Check your dad's location. He's still nine miles away.",
        caption="HE'S NOT HOME",
        badge="9 MILES AWAY",
    ),
    Beat(
        scene="phone",
        clock="2:16 AM",
        day=3,
        battery=11,
        sfx="buzz",
        narration="The knocking stops. A new message arrives. It knows you're awake.",
        caption="IT KNOWS",
        messages=[
            ("in", "Do NOT turn on the light."),
            ("out", "Who is this?"),
            ("in", "It's standing right outside."),
            ("in", "Pick one. Right now."),
        ],
    ),
    Beat(
        scene="choice",
        clock="2:16 AM",
        day=3,
        battery=11,
        sfx="heartbeat",
        narration="What do you do? A: Lock the door and trust the stranger. Or B: Open the door for your dad. Comment A or B for part two.",
        caption="WHAT DO YOU DO?",
        choice_a="TRUST THE STRANGER",
        choice_b="OPEN IT FOR DAD",
    ),
]


# ------------------------------------------------------------------ fonts
def _load_font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
    candidates = (
        ["C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/segoeuib.ttf",
         "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
         "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"]
        if bold else
        ["C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/segoeui.ttf",
         "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
         "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"]
    )
    for p in candidates:
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


FONT_CLOCK = _load_font(62, bold=True)
FONT_HUD = _load_font(28, bold=True)
FONT_CAPTION = _load_font(76, bold=True)
FONT_BADGE = _load_font(46, bold=True)
FONT_MSG = _load_font(36, bold=False)
FONT_MSG_B = _load_font(34, bold=True)
FONT_CHOICE_TITLE = _load_font(72, bold=True)
FONT_CHOICE = _load_font(44, bold=True)


def ffmpeg_exe() -> str:
    sys_ff = shutil.which("ffmpeg")
    if sys_ff:
        return sys_ff
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError as exc:
        raise RuntimeError("ffmpeg not found – install ffmpeg or `pip install imageio-ffmpeg`") from exc


# ------------------------------------------------------------------ audio
def generate_tts(text: str, out_mp3: str, voice: str = VOICE) -> float:
    """Generate neural narration mp3 using free edge-tts and return duration in seconds."""
    import edge_tts

    async def _run() -> None:
        comm = edge_tts.Communicate(text, voice, rate="-6%", pitch="-6Hz")
        await comm.save(out_mp3)

    asyncio.run(_run())
    return probe_duration(out_mp3)


def probe_duration(path: str) -> float:
    err = subprocess.run([ffmpeg_exe(), "-i", path], capture_output=True, text=True).stderr
    import re
    m = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", err)
    if not m:
        return 3.0
    return int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])


def generate_sfx_bed(path: str, total_s: float, cue_times: list[tuple[float, str]], sr: int = 22050) -> None:
    """Pure-Python original ambient horror drone + subtle SFX (zero copyright risk)."""
    n = int(total_s * sr)
    buf = [0.0] * n
    # Deep uneasy dual-sine drone (55 Hz + 58.2 Hz slow beating)
    for i in range(n):
        t = i / sr
        env = min(1.0, t / 0.8) * min(1.0, (total_s - t) / 0.8)
        w = 0.08 * math.sin(2 * math.pi * 55 * t) + 0.06 * math.sin(2 * math.pi * 58.2 * t)
        w += 0.025 * math.sin(2 * math.pi * 110 * t + 0.3 * math.sin(2 * math.pi * 0.25 * t))
        buf[i] = w * env

    for cue_t, kind in cue_times:
        start = int(cue_t * sr)
        if kind == "buzz":
            for k in range(2):
                s0 = start + int(k * 0.24 * sr)
                length = int(0.16 * sr)
                for j in range(length):
                    idx = s0 + j
                    if idx < n:
                        t = j / sr
                        buf[idx] += 0.22 * math.sin(2 * math.pi * 140 * t) * math.sin(math.pi * j / length)
        elif kind == "knock":
            for k in range(3):
                s0 = start + int(k * 0.55 * sr)
                length = int(0.18 * sr)
                for j in range(length):
                    idx = s0 + j
                    if idx < n:
                        t = j / sr
                        decay = math.exp(-t * 28)
                        buf[idx] += 0.48 * decay * math.sin(2 * math.pi * (95 - 30 * t) * t)
        elif kind == "heartbeat":
            for k in range(3):
                for beat_off, amp in ((0.0, 0.36), (0.22, 0.22)):
                    s0 = start + int((k * 0.95 + beat_off) * sr)
                    length = int(0.14 * sr)
                    for j in range(length):
                        idx = s0 + j
                        if idx < n:
                            t = j / sr
                            buf[idx] += amp * math.exp(-t * 22) * math.sin(2 * math.pi * 52 * t)

    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for v in buf:
            clamped = max(-0.98, min(0.98, v))
            frames += struct.pack("<h", int(clamped * 32767))
        wf.writeframes(frames)


# ------------------------------------------------------------------ drawing
def _draw_vignette(d: ImageDraw.ImageDraw) -> None:
    for i in range(0, 120, 6):
        alpha = int(160 * (1 - i / 120))
        d.rectangle([i, i, W - i, H - i], outline=(4, 5, 10, alpha), width=6)


def _draw_hud(d: ImageDraw.ImageDraw, beat: Beat, frame_i: int) -> None:
    # Subtle red recording dot + DAY
    if (frame_i // 18) % 2 == 0:
        d.ellipse([64, 96, 82, 114], fill=ACCENT_RED)
    d.text((96, 88), f"DAY {beat.day}", font=FONT_HUD, fill=ACCENT_RED)
    d.text((64, 128), beat.clock, font=FONT_CLOCK, fill=WHITE)
    batt_color = ACCENT_RED if beat.battery <= 20 else MUTED
    d.text((64, 212), f"BATTERY {beat.battery}%", font=FONT_HUD, fill=batt_color)
    d.text((64, 250), f"POPULATION {beat.population}", font=FONT_HUD, fill=MUTED)
    # Thin horizontal rule
    d.line([(64, 300), (W - 64, 300)], fill=(40, 50, 74), width=2)


def _draw_stickman(d: ImageDraw.ImageDraw, cx: int, cy: int, scale: float = 1.0, pose: str = "scared", pulse: float = 0.0) -> None:
    lw = max(4, int(14 * scale))
    r = int(52 * scale)
    # Faint white glow halo behind stickman
    for g in (18, 10):
        d.ellipse([cx - r - g, cy - int(120 * scale) - r - g, cx + r + g, cy - int(120 * scale) + r + g],
                  outline=(210, 225, 255, 28), width=4)
    head_cy = cy - int(120 * scale) + int(4 * math.sin(pulse))
    # Head
    d.ellipse([cx - r, head_cy - r, cx + r, head_cy + r], outline=WHITE, width=lw, fill=BG_DEEP)
    if pose == "scared":
        # Wide uneasy eyes
        d.ellipse([cx - int(22 * scale), head_cy - int(12 * scale), cx - int(8 * scale), head_cy + int(6 * scale)], fill=WHITE)
        d.ellipse([cx + int(8 * scale), head_cy - int(12 * scale), cx + int(22 * scale), head_cy + int(6 * scale)], fill=WHITE)
        # Curled body
        d.line([(cx, head_cy + r), (cx - int(12 * scale), cy + int(45 * scale))], fill=WHITE, width=lw)
        # Knees up
        d.line([(cx - int(12 * scale), cy + int(45 * scale)), (cx + int(65 * scale), cy + int(5 * scale))], fill=WHITE, width=lw)
        d.line([(cx + int(65 * scale), cy + int(5 * scale)), (cx + int(80 * scale), cy + int(115 * scale))], fill=WHITE, width=lw)
        # Arms hugging knees
        d.line([(cx - int(4 * scale), head_cy + r + int(26 * scale)), (cx + int(58 * scale), cy + int(20 * scale))], fill=WHITE, width=lw)
    else:
        # Standing alert
        d.line([(cx, head_cy + r), (cx, cy + int(105 * scale))], fill=WHITE, width=lw)
        d.line([(cx, head_cy + r + int(25 * scale)), (cx - int(65 * scale), cy + int(25 * scale))], fill=WHITE, width=lw)
        d.line([(cx, head_cy + r + int(25 * scale)), (cx + int(65 * scale), cy + int(15 * scale))], fill=WHITE, width=lw)
        d.line([(cx, cy + int(105 * scale)), (cx - int(55 * scale), cy + int(215 * scale))], fill=WHITE, width=lw)
        d.line([(cx, cy + int(105 * scale)), (cx + int(55 * scale), cy + int(215 * scale))], fill=WHITE, width=lw)


def _draw_phone_scene(d: ImageDraw.ImageDraw, beat: Beat, progress: float) -> None:
    # Subtle tilted-free centered sleek phone frame
    px1, py1, px2, py2 = 150, 410, W - 150, 1440
    # Soft outer phone screen glow
    d.rounded_rectangle([px1 - 14, py1 - 14, px2 + 14, py2 + 14], radius=76, fill=(24, 42, 78, 80))
    d.rounded_rectangle([px1, py1, px2, py2], radius=64, fill=(14, 18, 28), outline=(72, 86, 118), width=6)
    # Notch
    d.rounded_rectangle([W // 2 - 110, py1 + 22, W // 2 + 110, py1 + 56], radius=18, fill=(5, 7, 12))
    # Header
    d.ellipse([px1 + 52, py1 + 98, px1 + 132, py1 + 178], fill=(46, 56, 82))
    d.text((px1 + 78, py1 + 115), "?", font=FONT_BADGE, fill=WHITE)
    d.text((px1 + 158, py1 + 104), "Unknown Number", font=FONT_MSG_B, fill=WHITE)
    d.text((px1 + 158, py1 + 146), "last seen 3:12 AM", font=FONT_HUD, fill=ACCENT_RED)
    d.line([(px1 + 40, py1 + 206), (px2 - 40, py1 + 206)], fill=(38, 46, 68), width=2)

    # Reveal messages sequentially over the beat
    msgs = beat.messages
    visible = max(1, min(len(msgs), int(progress * (len(msgs) + 0.6)) + 1))
    y = py1 + 245
    for idx, (side, msg) in enumerate(msgs[:visible]):
        lines = textwrap.wrap(msg, width=22)
        bw = max(min(560, int(max(len(l) for l in lines) * 21) + 56), 190)
        bh = len(lines) * 48 + 34
        if side == "in":
            bx1, bx2 = px1 + 44, px1 + 44 + bw
            col = BUBBLE_IN
        else:
            bx2, bx1 = px2 - 44, px2 - 44 - bw
            col = BUBBLE_OUT
        d.rounded_rectangle([bx1, y, bx2, y + bh], radius=28, fill=col)
        for li, ln in enumerate(lines):
            d.text((bx1 + 26, y + 16 + li * 48), ln, font=FONT_MSG, fill=WHITE)
        y += bh + 28
    # Bottom input pill
    d.rounded_rectangle([px1 + 44, py2 - 110, px2 - 44, py2 - 42], radius=34, fill=(24, 30, 44), outline=(55, 65, 92), width=2)
    d.text((px1 + 78, py2 - 96), "Message…", font=FONT_MSG, fill=MUTED)


def _draw_room_scene(d: ImageDraw.ImageDraw, beat: Beat, progress: float, frame_i: int) -> None:
    # Dark bedroom walls + floor
    d.rectangle([0, 340, W, 1340], fill=WALL)
    d.rectangle([0, 1280, W, 1520], fill=(12, 15, 24))
    # Window with cold moonlight
    d.rectangle([120, 470, 440, 880], fill=(18, 30, 56), outline=(58, 72, 108), width=10)
    d.line([(280, 470), (280, 880)], fill=(58, 72, 108), width=8)
    d.line([(120, 675), (440, 675)], fill=(58, 72, 108), width=8)
    # Moonlight beam across floor
    d.polygon([(120, 880), (440, 880), (620, 1360), (20, 1360)], fill=(120, 160, 255, 20))
    # Door on right
    dx1, dy1, dx2, dy2 = 700, 560, 970, 1300
    d.rectangle([dx1, dy1, dx2, dy2], fill=(26, 32, 48), outline=(74, 86, 118), width=8)
    d.ellipse([dx1 + 28, dy1 + 370, dx1 + 54, dy1 + 396], fill=ACCENT_YELLOW)
    # Pulsing sound-wave knock rings
    if beat.sfx == "knock" or beat.badge:
        phase = (frame_i % 30) / 30.0
        for ring in range(3):
            rr = int(60 + ((phase + ring * 0.33) % 1.0) * 240)
            alpha = int(200 * (1 - ((phase + ring * 0.33) % 1.0)))
            d.arc([dx1 - rr, 880 - rr, dx1 + rr, 880 + rr], start=110, end=250,
                  fill=(255, 92, 92, alpha), width=6)
    # Stickman huddled in corner
    _draw_stickman(d, 380, 1180, scale=1.35, pose="scared", pulse=frame_i * 0.14)
    if beat.badge:
        ang_w, ang_h = 340, 92
        bx, by = W // 2 - ang_w // 2, 405
        d.rounded_rectangle([bx, by, bx + ang_w, by + ang_h], radius=16, fill=ACCENT_RED)
        d.text((bx + 62, by + 18), beat.badge, font=FONT_BADGE, fill=WHITE)


def _draw_hallway_scene(d: ImageDraw.ImageDraw, beat: Beat, progress: float, frame_i: int) -> None:
    # Vertical cross-section of dark apartment building
    d.rectangle([0, 340, W, 1500], fill=(12, 16, 28))
    floor_h = 260
    for f in range(4):
        fy = 410 + f * floor_h
        d.rectangle([100, fy, W - 100, fy + floor_h - 14], fill=(20, 26, 44), outline=(52, 64, 92), width=4)
        # Stairwell on right
        d.rectangle([W - 270, fy, W - 100, fy + floor_h - 14], fill=(14, 18, 30), outline=(44, 54, 78), width=3)
        d.text((W - 210, fy + 24), str(11 - f), font=FONT_HUD, fill=MUTED)
        # Small glowing window on floor 9
        if f == 2:
            d.rectangle([180, fy + 50, 340, fy + 165], fill=(42, 66, 112), outline=(88, 116, 168), width=4)
            # Our stickman watching from inside
            _draw_stickman(d, 490, fy + 150, scale=0.62, pose="stand", pulse=frame_i * 0.1)
            # Creepy faint shadow figure on the stairwell side
            flicker = 180 + int(60 * math.sin(frame_i * 0.25))
            d.ellipse([W - 235, fy + 70, W - 195, fy + 110], fill=(235, 65, 78, flicker))
            d.line([(W - 215, fy + 110), (W - 215, fy + 215)], fill=(235, 65, 78, flicker), width=10)
    if beat.badge:
        bx, by = W // 2 - 220, 1400
        d.rounded_rectangle([bx, by, bx + 440, by + 76], radius=16, fill=(28, 36, 58), outline=ACCENT_RED, width=4)
        d.text((bx + 54, by + 16), beat.badge, font=FONT_BADGE, fill=ACCENT_RED)


def _draw_choice_scene(d: ImageDraw.ImageDraw, beat: Beat, progress: float, frame_i: int) -> None:
    d.rectangle([0, 340, W, 1500], fill=BG)
    tw = d.textlength("WHAT DO YOU DO?", font=FONT_CHOICE_TITLE)
    d.text(((W - tw) / 2, 540), "WHAT DO YOU DO?", font=FONT_CHOICE_TITLE, fill=WHITE)

    pulse = int(8 * math.sin(frame_i * 0.18))
    cards = [
        ("A", beat.choice_a or "OPTION A", ACCENT_BLUE, 760),
        ("B", beat.choice_b or "OPTION B", ACCENT_RED, 990),
    ]
    for letter, label, color, cy in cards:
        pad = pulse if letter == "A" else -pulse
        d.rounded_rectangle([96 - pad // 2, cy, W - 96 + pad // 2, cy + 168], radius=30,
                            fill=CARD, outline=color, width=6)
        d.ellipse([136, cy + 40, 224, cy + 128], fill=color)
        d.text((163, cy + 56), letter, font=FONT_BADGE, fill=WHITE)
        d.text((262, cy + 58), label, font=FONT_CHOICE, fill=WHITE)

    sub = "COMMENT A OR B FOR PART 2"
    sw = d.textlength(sub, font=FONT_MSG_B)
    d.text(((W - sw) / 2, 1255), sub, font=FONT_MSG_B, fill=ACCENT_YELLOW)


def _draw_caption(d: ImageDraw.ImageDraw, text: str) -> None:
    if not text:
        return
    words = text.upper().split()
    x_lines = textwrap.wrap(" ".join(words), width=16)
    y = 1560
    for ln in x_lines[:2]:
        lw = d.textlength(ln, font=FONT_CAPTION)
        x = (W - lw) / 2
        # Thick black outline for high readability
        for ox, oy in ((-4, -4), (4, -4), (-4, 4), (4, 4), (0, 5)):
            d.text((x + ox, y + oy), ln, font=FONT_CAPTION, fill=(0, 0, 0))
        d.text((x, y), ln, font=FONT_CAPTION, fill=ACCENT_YELLOW)
        y += 90


def render_frame(beat: Beat, progress: float, frame_i: int) -> Image.Image:
    img = Image.new("RGBA", (W, H), BG + (255,))
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    if beat.scene == "phone":
        _draw_phone_scene(d, beat, progress)
    elif beat.scene == "room":
        _draw_room_scene(d, beat, progress, frame_i)
    elif beat.scene == "hallway":
        _draw_hallway_scene(d, beat, progress, frame_i)
    else:
        _draw_choice_scene(d, beat, progress, frame_i)
    _draw_hud(d, beat, frame_i)
    _draw_vignette(d)
    _draw_caption(d, beat.caption)
    # Subtle grain dots for cinematic feel (deterministic per frame bucket)
    rng = random.Random(frame_i // 3)
    for _ in range(35):
        gx, gy = rng.randint(0, W - 1), rng.randint(0, H - 1)
        d.point((gx, gy), fill=(255, 255, 255, 28))
    return Image.alpha_composite(img, overlay).convert("RGB")


# ------------------------------------------------------------------ pipeline
def render_reel(story: list[Beat], out_mp4: str, voice: str = VOICE) -> str:
    """Render a full 1080x1920 H.264/AAC Instagram Reel MP4 from a list of Beats."""
    ff = ffmpeg_exe()
    with tempfile.TemporaryDirectory() as tmp:
        # 1. Generate narration per beat and measure exact timing
        beat_audio: list[tuple[str, float]] = []
        cue_times: list[tuple[float, str]] = []
        t_cursor = 0.0
        for i, beat in enumerate(story):
            mp3 = os.path.join(tmp, f"b{i}.mp3")
            dur = generate_tts(beat.narration, mp3, voice=voice)
            # Slight breathing pause after each beat
            beat_dur = max(2.2, dur + 0.35)
            beat_audio.append((mp3, beat_dur))
            if beat.sfx:
                cue_times.append((t_cursor + 0.15, beat.sfx))
            t_cursor += beat_dur
        total_s = t_cursor
        log.info("total reel duration: %.1fs (%d beats)", total_s, len(story))

        # 2. Build voice concat list (pad each beat with silence to match beat_dur)
        padded_wavs = []
        for i, (mp3, beat_dur) in enumerate(beat_audio):
            wav = os.path.join(tmp, f"v{i}.wav")
            subprocess.run([
                ff, "-y", "-v", "error", "-i", mp3,
                "-af", f"apad=whole_dur={beat_dur:.3f}",
                "-ar", "44100", "-ac", "2", wav
            ], check=True)
            padded_wavs.append(wav)
        concat_txt = os.path.join(tmp, "concat.txt")
        with open(concat_txt, "w", encoding="utf-8") as f:
            for w in padded_wavs:
                f.write(f"file '{w.replace(os.sep, '/')}'\n")
        voice_wav = os.path.join(tmp, "voice.wav")
        subprocess.run([ff, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", concat_txt,
                        "-c:a", "pcm_s16le", voice_wav], check=True)

        # 3. Generate original ambient suspense drone + SFX bed
        bed_wav = os.path.join(tmp, "bed.wav")
        generate_sfx_bed(bed_wav, total_s, cue_times)

        # 4. Mix voice + drone bed and pipe raw RGB frames straight into ffmpeg
        cmd = [
            ff, "-y", "-v", "error",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
            "-i", voice_wav,
            "-i", bed_wav,
            "-filter_complex", "[1:a]volume=1.0[v];[2:a]volume=0.85[b];[v][b]amix=inputs=2:duration=first[a]",
            "-map", "0:v", "-map", "[a]",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-profile:v", "high", "-level", "4.0", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
            "-movflags", "+faststart",
            out_mp4,
        ]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
        assert proc.stdin is not None
        frame_i = 0
        for beat, (_, beat_dur) in zip(story, beat_audio):
            n_frames = max(1, int(round(beat_dur * FPS)))
            for fi in range(n_frames):
                img = render_frame(beat, fi / n_frames, frame_i)
                proc.stdin.write(img.tobytes())
                frame_i += 1
        proc.stdin.close()
        rc = proc.wait()
        if rc != 0:
            raise RuntimeError(f"ffmpeg exited with code {rc}")
    return out_mp4


def generate_story_with_gemini(api_key: str, model: str = "gemini-2.5-flash",
                               theme: str = "night horror / last person on earth") -> list[Beat]:
    """Generate a fresh 6-beat stickman thriller story JSON using Gemini free tier."""
    import requests
    prompt = (
        f"Write a suspenseful, viral 6-beat interactive stickman Instagram Reel story. Theme: {theme}. "
        "Return ONLY valid JSON array of 6 objects with keys: "
        "scene ('phone'|'room'|'hallway'|'choice' — last beat MUST be 'choice'), "
        "clock (e.g. '2:14 AM'), day (int), battery (int), "
        "narration (1-2 short punchy spoken sentences), "
        "caption (2-3 UPPERCASE words), "
        "sfx ('buzz'|'knock'|'heartbeat'|''), "
        "badge (optional short stamp like 'RULE #3'), "
        "messages (array of ['in'|'out', text] for 'phone' scenes), "
        "choice_a (short A option on last beat), choice_b (short B option on last beat). "
        "No markdown fences, no commentary."
    )
    r = requests.post(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        params={"key": api_key},
        json={"contents": [{"parts": [{"text": prompt}]}]},
        timeout=60,
    )
    r.raise_for_status()
    raw = r.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
    raw = raw.removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    items = json.loads(raw)
    return [Beat(
        scene=it.get("scene", "room"),
        clock=it.get("clock", "2:14 AM"),
        narration=it["narration"],
        caption=it.get("caption", ""),
        messages=[tuple(m) for m in (it.get("messages") or [])],
        badge=it.get("badge", ""),
        sfx=it.get("sfx", ""),
        choice_a=it.get("choice_a", ""),
        choice_b=it.get("choice_b", ""),
        battery=int(it.get("battery", 14)),
        day=int(it.get("day", 3)),
    ) for it in items]


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    out = sys.argv[1] if len(sys.argv) > 1 else "prototype_reel.mp4"
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    story = SAMPLE_STORY
    if api_key:
        try:
            story = generate_story_with_gemini(api_key)
            log.info("generated %d-beat story with Gemini", len(story))
        except Exception as exc:  # noqa: BLE001
            log.warning("Gemini story failed (%s), using built-in template", exc)
    render_reel(story, out)
    log.info("rendered %s (%.1f MB)", out, os.path.getsize(out) / 1_048_576)
    return 0


if __name__ == "__main__":
    sys.exit(main())
