"""Step 3 (~45-60s): Slice 4x 2x2 grids into 16 crisp 1080x1920 panels, render all scenes across CPU cores,
send to Telegram, and optionally upload straight into the page's Google Drive folder (`--upload-drive`).

Usage:
    python tools/puppet_reel/slice_render_send.py [--work-dir tools/puppet_reel/out] [--page page2] [--upload-drive] [--no-send]
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import re
import subprocess
import sys
import time
import wave
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
from pathlib import Path

import numpy as np
import requests
from dotenv import load_dotenv
from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

W, H, FPS = 1080, 1920, 30
TR = 7
FONT = str(HERE / "BebasNeue.ttf")
CREAM, YELLOW, NAVY = (248, 242, 230), (246, 198, 60), (27, 38, 70)
PAPER, CHARCOAL, CORAL = (244, 239, 230), (40, 40, 42), (240, 100, 60)

random.seed(7)
COLORS = [(240, 100, 60), (246, 198, 60), (64, 160, 150), (248, 242, 230), (230, 120, 160), (120, 150, 230)]
FLECKS = [dict(x=random.uniform(0, W), y=random.uniform(0, H), vx=random.uniform(-18, 18), vy=random.uniform(12, 36),
               s=random.uniform(6, 14), r=random.uniform(0, 6.28), vr=random.uniform(-1.5, 1.5),
               c=random.choice(COLORS), n=random.choice([3, 4])) for _ in range(26)]

# Precompute subtle 1080p cold-pressed paper micro-tooth + gentle edge vignette (zero per-frame cost!)
_rng = np.random.default_rng(42)
_GRAIN = _rng.normal(0.0, 0.9, (H, W, 1)).astype(np.float32)
_yy = np.linspace(-1.0, 1.0, H, dtype=np.float32)[:, None]
_xx = np.linspace(-1.0, 1.0, W, dtype=np.float32)[None, :]
_VIG = (1.0 - 0.06 * np.clip((_xx * _xx * 0.85 + _yy * _yy * 0.65) ** 1.45, 0.0, 1.0))[..., None]
# Smooth foreground marionette articulation mask (upper body/arms/head pivot at brass pins while backdrop stays 100% anchored)
_PUPPET_Y = np.exp(-0.5 * ((np.linspace(0.0, 1.0, H, dtype=np.float32) - 0.44) / 0.14) ** 2)[:, None]
_PUPPET_X = np.exp(-0.5 * ((np.linspace(0.0, 1.0, W, dtype=np.float32) - 0.50) / 0.21) ** 2)[None, :]
_RAW_MASK = (_PUPPET_Y * _PUPPET_X).astype(np.float32)
_PUPPET_MASK = np.where(_RAW_MASK >= 0.05, _RAW_MASK, 0.0).astype(np.float32)
_WARP_Y0, _WARP_Y1 = 220, 1480
_BASE_X = np.arange(W, dtype=np.float32)[None, :]

_POWER_BEAT_WORDS = {
    "CHHAKKA", "CHHAKKE", "CHAUKA", "SIX", "OUT", "WICKET", "FIFTY", "PACHAAS",
    "SHATAK", "CENTURY", "CHHATTEES", "TEES", "SALUTE", "NAAM", "JEET", "CHAMPION",
}


def font(sz):
    return ImageFont.truetype(FONT, sz)


def cover(img, w, h):
    s = max(w / img.width, h / img.height)
    img = img.resize((math.ceil(img.width * s), math.ceil(img.height * s)), Image.LANCZOS)
    x, y = (img.width - w) // 2, (img.height - h) // 2
    return img.crop((x, y, x + w, y + h))


def resolve_grid_path(p: str) -> str:
    if p and os.path.exists(p):
        return p
    bname = os.path.basename((p or "").strip().strip("`\"'"))
    if not bname:
        return p
    brain = Path.home() / ".gemini" / "antigravity" / "brain"
    if brain.exists():
        for root, _, files in os.walk(brain):
            if bname in files:
                return os.path.join(root, bname)
    return p


def slice_2x2_grid(grid_path: str, grid_idx: int, panels_dir: str):
    """Auto-detect center vertical & horizontal gutter lines and slice 4 border-free 1080x1920 panels."""
    im = Image.open(resolve_grid_path(grid_path)).convert("RGB")
    gw, gh = im.size
    arr = np.asarray(im).astype(np.float32)

    x_lo, x_hi = int(gw * 0.45), int(gw * 0.55)
    col_std = arr[int(gh * 0.1):int(gh * 0.9), x_lo:x_hi].std(axis=(0, 2))
    mid_x = x_lo + int(np.argmin(col_std))

    y_lo, y_hi = int(gh * 0.45), int(gh * 0.55)
    row_std = arr[y_lo:y_hi, int(gw * 0.1):int(gw * 0.9)].std(axis=(1, 2))
    mid_y = y_lo + int(np.argmin(row_std))

    quads = [
        (0, 0, mid_x, mid_y),
        (mid_x, 0, gw, mid_y),
        (0, mid_y, mid_x, gh),
        (mid_x, mid_y, gw, gh),
    ]
    for q_idx, (x0, y0, x1, y1) in enumerate(quads):
        qw, qh = x1 - x0, y1 - y0
        ix, iy = int(qw * 0.042), int(qh * 0.036)
        sub = im.crop((x0 + ix, y0 + iy, x1 - ix, y1 - iy))
        # Trim any residual bright white gutter pixels on outer edges
        s_arr = np.asarray(sub)
        while s_arr.shape[1] > 80 and s_arr[:, 0].mean() > 242:
            s_arr = s_arr[:, 1:]
        while s_arr.shape[1] > 80 and s_arr[:, -1].mean() > 242:
            s_arr = s_arr[:, :-1]
        while s_arr.shape[0] > 80 and s_arr[0, :].mean() > 242:
            s_arr = s_arr[1:, :]
        while s_arr.shape[0] > 80 and s_arr[-1, :].mean() > 242:
            s_arr = s_arr[:-1, :]
        panel = cover(Image.fromarray(s_arr), W, H).filter(ImageFilter.UnsharpMask(radius=1.4, percent=85, threshold=2))
        panel.save(os.path.join(panels_dir, f"p{grid_idx * 4 + q_idx}.jpg"), quality=96)


def load_panel_big(panel_idx: int, zoom: float, flip: bool, grade: str, panels_dir: str, *, max_push: float = 1.045):
    # Prefer lossless PNG if present to avoid extra JPEG generation loss
    png_path = os.path.join(panels_dir, f"p{panel_idx}.png")
    src_path = png_path if os.path.exists(png_path) else os.path.join(panels_dir, f"p{panel_idx}.jpg")
    img = cover(Image.open(src_path).convert("RGB"), W, H)
    # Gentle watercolor ink-line polish (avoid over-sharpen halos when paired with ffmpeg CAS)
    img = img.filter(ImageFilter.UnsharpMask(radius=0.95, percent=65, threshold=3))
    a = np.asarray(img, dtype=np.float32) / 255.0
    if grade == "night":
        lum = a.mean(axis=2, keepdims=True)
        tint = np.array([0.74, 0.78, 1.06], np.float32)
        a = np.clip((0.78 * a + 0.22 * lum * tint) ** 0.98, 0.0, 1.0)
    arr = (a * 255.0) * _VIG + _GRAIN
    img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    if flip:
        img = img.transpose(Image.FLIP_LEFT_RIGHT)
    if zoom and zoom > 1.01:
        cw, ch = int(W / zoom), int(H / zoom)
        ox, oy = (W - cw) // 2, int((H - ch) * 0.45)
        img = img.crop((ox, oy, ox + cw, oy + ch)).resize((W, H), Image.LANCZOS)
    return img.resize((int(W * max_push) + 2, int(H * max_push) + 2), Image.LANCZOS)


def detect_sub_beats(sc: dict) -> list[dict]:
    """Break any multi-sentence or >1.45s scene into rapid <=1.4s visual beat cuts & power-word impacts."""
    words = sc.get("words") or []
    dur = float(sc.get("dur") or 2.0)
    if not words:
        return [{"t0": 0.0, "t1": dur, "power": False, "word": ""}]

    beats = [{"t0": 0.0, "power": clean_word(words[0][2]).strip("!?") in _POWER_BEAT_WORDS, "word": clean_word(words[0][2])}]
    last_t = 0.0
    for idx in range(1, len(words)):
        w_start = float(words[idx][0])
        prev_raw = str(words[idx - 1][2]).strip()
        cur_clean = clean_word(words[idx][2]).strip("!?")
        prev_ended_sentence = prev_raw.endswith((".", "!", "?", "।"))
        is_power = cur_clean in _POWER_BEAT_WORDS or str(words[idx][2]).strip().endswith("!")
        gap = w_start - last_t
        if (is_power and gap >= 0.38) or (prev_ended_sentence and gap >= 0.55) or (gap >= 1.42):
            if dur - w_start >= 0.34:
                beats.append({"t0": w_start, "power": is_power, "word": cur_clean})
                last_t = w_start

    for bi in range(len(beats)):
        beats[bi]["t1"] = beats[bi + 1]["t0"] if bi + 1 < len(beats) else dur
    return beats


def _articulate_marionette_foreground(fr_img: Image.Image, t: float, words: list, is_power: bool, local_t: float) -> Image.Image:
    """Apply real hinged paper-marionette torso/arm/head sway & speaking pulse while background stays 100% parallax-locked."""
    word_pulse = 0.0
    for w0, w1, _ in words:
        dt = t - float(w0)
        if 0.0 <= dt <= 0.24:
            word_pulse = max(word_pulse, math.sin(math.pi * dt / 0.24))
    hit_swing = (13.0 * math.exp(-local_t * 14.0) * math.sin(local_t * 36.0)) if (is_power and local_t < 0.32) else 0.0
    sway_px = 6.2 * math.sin(2.0 * math.pi * 0.92 * t) + 7.4 * word_pulse * math.cos(2.0 * math.pi * 1.85 * t) + hit_swing
    if abs(sway_px) < 0.35:
        return fr_img

    arr = np.asarray(fr_img).copy()
    band = arr[_WARP_Y0:_WARP_Y1]
    shift = (sway_px * _PUPPET_MASK[_WARP_Y0:_WARP_Y1]).astype(np.float32)
    src_x = np.clip(_BASE_X - shift, 0.0, W - 1.001)
    x0 = src_x.astype(np.int32)
    fx = (src_x - x0)[..., None]
    rows = np.arange(_WARP_Y1 - _WARP_Y0)[:, None]
    arr[_WARP_Y0:_WARP_Y1] = ((1.0 - fx) * band[rows, x0] + fx * band[rows, np.minimum(x0 + 1, W - 1)]).astype(np.uint8)
    return Image.fromarray(arr)


def _draw_flying_paper_six(fr: Image.Image, beat_idx: int, local_t: float, b_dur: float) -> Image.Image:
    """Launch a handcrafted die-cut red leather paper cricket ball with cream border & golden arc across the stadium sky."""
    u = min(1.0, local_t / min(0.56, max(0.32, b_dur * 0.88)))
    if u >= 0.99:
        return fr
    # Alternate trajectories (high lofted cover-drive right, square-leg launch left, straight sightscreen rocket)
    trajs = (
        (0.60, 0.37, 0.93, 0.09, -150.0),
        (0.54, 0.38, 0.10, 0.11, -165.0),
        (0.58, 0.36, 0.82, 0.06, -180.0),
    )
    x0, y0, x1, y1, arc_h = trajs[beat_idx % len(trajs)]
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    # Soft cream/gold paper motion trail behind the soaring ball
    trail_pts = []
    for k in range(8):
        uk = max(0.0, u - (7 - k) * 0.032)
        tx = W * (x0 + (x1 - x0) * uk)
        ty = H * (y0 + (y1 - y0) * uk) + arc_h * math.sin(math.pi * uk)
        trail_pts.append((tx, ty))
    for k in range(1, len(trail_pts)):
        alpha = int(175 * (k / len(trail_pts)) * (1.0 - 0.55 * u))
        w_ln = max(2, int(11 * (k / len(trail_pts))))
        d.line([trail_pts[k - 1], trail_pts[k]], fill=(252, 232, 162, alpha), width=w_ln)

    bx, by = trail_pts[-1]
    r = int(28 * (1.05 - 0.38 * u))
    # Drop shadow + cream die-cut cardstock rim + crimson leather ball + white stitched seam
    d.ellipse([bx - r + 4, by - r + 6, bx + r + 4, by + r + 6], fill=(0, 0, 0, 95))
    d.ellipse([bx - r - 5, by - r - 5, bx + r + 5, by + r + 5], fill=CREAM + (255,))
    d.ellipse([bx - r, by - r, bx + r, by + r], fill=(186, 38, 42, 255))
    d.arc([bx - int(r * 0.75), by - int(r * 0.75), bx + int(r * 0.75), by + int(r * 0.75)], start=25, end=205, fill=CREAM + (235,), width=3)
    return Image.alpha_composite(fr.convert("RGBA"), overlay).convert("RGB")


def scene_art(
    big,
    t,
    dur,
    sub_beats=None,
    words=None,
    scene_idx=0,
    *,
    enable_dynamic_fx: bool = False,
):
    if not enable_dynamic_fx:
        # Clean, rock-steady MS-Dhoni cinema push-in: single LANCZOS crop, ZERO jelly warp, ZERO tilt, ZERO jump-cuts!
        p = min(1.0, max(0.0, t) / max(dur, 0.01))
        ease = 1.0 - (1.0 - p) * (1.0 - p)
        z = 1.0 + 0.042 * ease
        cw, ch = big.width / z, big.height / z
        cx, cy = big.width / 2.0, big.height / 2.0
        return big.resize((W, H), Image.LANCZOS, box=(cx - cw / 2.0, cy - ch / 2.0, cx + cw / 2.0, cy + ch / 2.0))

    beats = sub_beats or [{"t0": 0.0, "t1": max(dur, 0.01), "power": False, "word": ""}]
    bi = 0
    for idx, b in enumerate(beats):
        if t >= b["t0"] - 1e-4:
            bi = idx
    b = beats[bi]
    b_dur = max(0.18, b["t1"] - b["t0"])
    local_t = max(0.0, t - b["t0"])
    p = min(1.0, local_t / b_dur)
    ease = 1.0 - (1.0 - p) * (1.0 - p)

    # Distinct camera framing per sub-beat so no static frame ever sits still >1.4s!
    presets = (
        (1.02, 1.06, 0.50, 0.50, 0.0),    # 0: clean full puppet stage
        (1.12, 1.16, 0.50, 0.43, 1.3),    # 1: expressive upper-body / face push-in
        (1.07, 1.11, 0.47, 0.48, -1.4),   # 2: dynamic left marionette stage angle
        (1.15, 1.19, 0.53, 0.44, 1.7),    # 3: tight hero action cut
    )
    if len(beats) == 1:
        z0, z1, fx, fy, tilt = presets[scene_idx % 2]
        tilt *= 0.45
    else:
        z0, z1, fx, fy, tilt = presets[(scene_idx + bi) % len(presets)]

    # Tactile damped spring pop + micro camera shake on sub-beat cuts & power words ("Chhakka!", "Naam!", "50!")
    pop = 0.0
    shake_x = shake_y = 0.0
    if (bi > 0 or b.get("power")) and local_t < 0.18:
        amp = 0.036 if b.get("power") else 0.020
        pop = amp * math.exp(-local_t * 22.0) * math.cos(local_t * 46.0)
        if b.get("power"):
            jolt = 9.0 * math.exp(-local_t * 26.0)
            shake_x = jolt * math.sin(local_t * 95.0)
            shake_y = -abs(jolt) * 0.65

    z = max(1.005, z0 + (z1 - z0) * ease + pop)
    cw, ch = big.width / z, big.height / z
    cx = np.clip(big.width * fx + shake_x, cw / 2.0, big.width - cw / 2.0)
    cy = np.clip(big.height * fy + shake_y, ch / 2.0, big.height - ch / 2.0)
    fr = big.resize((W, H), Image.BICUBIC, box=(cx - cw / 2.0, cy - ch / 2.0, cx + cw / 2.0, cy + ch / 2.0))
    if abs(tilt) > 0.15:
        fr = fr.rotate(tilt * (0.65 + 0.35 * ease), resample=Image.BICUBIC, expand=False)
        # Crop tiny 1.8% outer margin after rotation so corners never show black triangles
        mx, my = int(W * 0.022), int(H * 0.022)
        fr = fr.crop((mx, my, W - mx, H - my)).resize((W, H), Image.BICUBIC)

    fr = _articulate_marionette_foreground(fr, t, words or [], bool(b.get("power")), local_t)
    if str(b.get("word") or "").strip("!?") in {"CHHAKKA", "CHHAKKE"}:
        fr = _draw_flying_paper_six(fr, bi, local_t, b_dur)

    # Warm stadium golden flash rim on power impacts (e.g. each six / reveal!)
    if b.get("power") and local_t < 0.12:
        fl = (1.0 - local_t / 0.12) * 0.14
        arr = np.asarray(fr, dtype=np.float32)
        arr = arr * (1.0 - fl) + np.array([255.0, 236.0, 175.0], dtype=np.float32) * fl
        fr = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    return fr


def split_rgba(im_rgba):
    return im_rgba.convert("RGB"), im_rgba.getchannel("A")


def torn_strip(text):
    sz = 68
    f = font(sz)
    while f.getlength(text) > 860 and sz > 44:
        sz -= 2; f = font(sz)
    tw = int(f.getlength(text))
    pw, ph = tw + 82, sz + 38
    im = Image.new("RGBA", (pw + 40, ph + 44), (0, 0, 0, 0))
    rnd = random.Random(hash(text) & 0xffff)
    top = [(20 + x, 22 + rnd.randint(0, 6)) for x in range(0, pw + 1, 14)]
    bot = [(20 + x, 22 + ph - rnd.randint(0, 6)) for x in range(pw, -1, -14)]
    poly = top + [(20 + pw, 22 + ph)] + bot
    sh = Image.new("RGBA", im.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).polygon([(x + 4, y + 6) for x, y in poly], fill=(0, 0, 0, 95))
    im = Image.alpha_composite(im, sh.filter(ImageFilter.GaussianBlur(5)))
    d = ImageDraw.Draw(im)
    d.polygon(poly, fill=PAPER + (255,))
    for _ in range(36):
        x, y = rnd.randint(24, pw + 16), rnd.randint(28, ph + 14)
        d.line([(x, y), (x + rnd.randint(4, 14), y + rnd.randint(-2, 2))], fill=(225, 218, 205, 255), width=1)
    # Small shiny gold brass split-pin rivet pinning the documentary stamp at top-center
    pin_x, pin_y = int(20 + pw / 2), 23
    d.ellipse([pin_x - 8, pin_y - 8, pin_x + 8, pin_y + 8], fill=(196, 152, 48, 255), outline=(120, 88, 22, 255), width=2)
    d.ellipse([pin_x - 3, pin_y - 5, pin_x + 2, pin_y], fill=(252, 232, 146, 255))
    d.text((20 + pw / 2, 22 + ph / 2 + 4), text, font=f, fill=CHARCOAL, anchor="mm")
    return split_rgba(im.rotate(0.7, resample=Image.BICUBIC, expand=True))


_NUM_WORD_MAP = {
    "EK": "1", "DO": "2", "TEEN": "3", "CHAAR": "4", "PAANCH": "5", "CHHE": "6",
    "SAAT": "7", "AATH": "8", "DAS": "10", "BAARAH": "12", "CHAUDAH": "14",
    "UNNEES": "19", "BEES": "20", "TEES": "30", "CHHATTEES": "36", "PACHAAS": "50", "SAU": "100",
}


def extract_scorecard_events(sc: dict) -> list[dict]:
    """Extract in-world die-cut paper scoreboard popups (progressive 6x6 counter or key match stats) like @shreyesbagall."""
    words = sc.get("words") or []
    dur = float(sc.get("dur") or 2.0)
    strip = str(sc.get("top_strip") or "").upper()
    roman_low = str(sc.get("roman") or "").lower()
    events: list[dict] = []

    # Keep the Hero Name Reveal portrait ("Naam — [Full Name]!") 100% clean around the raised bat & confetti!
    if "naam" in roman_low and len(words) <= 6:
        return []

    # 1) Progressive live scoreboard counter for repeated sixes ("Chhakka. Chhakka...")!
    six_hits = [w for w in words if clean_word(w[2]).strip("!?") in {"CHHAKKA", "CHHAKKE"}]
    if len(six_hits) >= 3:
        for idx, w in enumerate(six_hits, start=1):
            t0 = float(w[0])
            dots = " ".join(["6"] * idx)
            events.append({"t0": t0, "header": f"BALL {idx} OF 6", "big": f"{idx * 6} RUNS", "sub": dots})
        # Follow-up milestone cards in the same climax scene ("36 run", "12 gend 50")
        for i, w in enumerate(words):
            cw = clean_word(w[2]).strip("!?")
            if cw in {"CHHATTEES", "36"}:
                events.append({"t0": float(w[0]), "header": "1 OVER RECORD", "big": "36 RUNS", "sub": "6 BALLS • 6 SIXES"})
            elif cw in {"PACHAAS", "50", "FIFTY"}:
                events.append({"t0": float(w[0]), "header": "WORLD RECORD", "big": "50*", "sub": "SIRF 12 BALLS"})
        events.sort(key=lambda e: e["t0"])
        for i in range(len(events)):
            events[i]["t1"] = events[i + 1]["t0"] if i + 1 < len(events) else dur
        return events

    # 2) Concrete match scoreboard / stat stamp ONLY for genuine cricket scores & records (NEVER calendar days/years!)
    m_score = re.search(r"\b(\d{1,3}/\d{1,2}|\d{1,3}\*)\b", strip + " " + str(sc.get("roman") or ""))
    if m_score:
        return [{"t0": 0.18, "t1": dur, "header": "SCOREBOARD", "big": m_score.group(1), "sub": strip[:20]}]

    m_pair = re.search(r"\b(\d+)\s+(GEND|OVER|RUN|CHHAKKE|WICKET|BALL)\b", strip)
    if m_pair and "DOST KO BHEJO" not in strip:
        num_s, unit_s = m_pair.group(1), m_pair.group(2)
        rhs = strip.split("—")[-1].strip() if "—" in strip else f"{num_s} {unit_s}"
        if len(rhs) <= 16:
            return [{"t0": 0.20, "t1": dur, "header": f"{num_s} {unit_s}", "big": rhs, "sub": "SCOREBOARD"}]

    for i, w in enumerate(words):
        cw = clean_word(w[2]).strip("!?")
        if cw in {"TEES", "30"} and any(clean_word(x[2]).strip("!?") == "RUN" for x in words):
            return [{"t0": max(0.15, float(w[0]) - 0.1), "t1": dur, "header": "1 OVER COST", "big": "30 RUNS", "sub": "5 SIXES CONCEDED"}]
        if cw in {"PACHAAS", "FIFTY", "SHATAK", "100"}:
            val = "100*" if cw in {"SHATAK", "100"} else "50*"
            return [{"t0": max(0.15, float(w[0]) - 0.1), "t1": dur, "header": "MILESTONE", "big": val, "sub": strip[:20]}]
    return []


def make_paper_scorecard(header: str, big_stat: str, sub_label: str, cache: dict):
    """Render an @shreyesbagall-style die-cut dark-emerald/navy stadium chalkboard paper card with brass pin."""
    key = ("sc_card", header, big_stat, sub_label)
    if key in cache:
        return cache[key]
    f_hdr = font(30)
    sz_big = 74
    f_big = font(sz_big)
    while f_big.getlength(big_stat) > 236 and sz_big > 36:
        sz_big -= 3; f_big = font(sz_big)
    f_sub = font(26)

    cw, ch = 276, 186
    im = Image.new("RGBA", (cw + 36, ch + 44), (0, 0, 0, 0))
    sh = Image.new("RGBA", im.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle([22, 26, 22 + cw, 26 + ch], radius=18, fill=(0, 0, 0, 115))
    im = Image.alpha_composite(im, sh.filter(ImageFilter.GaussianBlur(6)))

    d = ImageDraw.Draw(im)
    # Cream cardstock die-cut backing + dark stadium scoreboard slate inner card
    d.rounded_rectangle([16, 18, 16 + cw, 18 + ch], radius=18, fill=CREAM + (255,))
    d.rounded_rectangle([24, 26, 8 + cw, 10 + ch], radius=13, fill=(24, 48, 42, 255))
    # Brass split-pin rivet at top center
    px, py = 16 + cw // 2, 20
    d.ellipse([px - 9, py - 9, px + 9, py + 9], fill=(204, 158, 52, 255), outline=(120, 88, 22, 255), width=2)
    d.ellipse([px - 3, py - 5, px + 2, py], fill=(255, 238, 156, 255))

    cx = 16 + cw / 2
    d.text((cx, 52), header[:20], font=f_hdr, fill=CREAM + (235,), anchor="mm")
    d.line([(38, 70), (cw - 6, 70)], fill=(246, 198, 60, 130), width=2)
    d.text((cx, 114), big_stat, font=f_big, fill=YELLOW + (255,), anchor="mm")
    d.text((cx, 164), sub_label[:22], font=f_sub, fill=CREAM + (230,), anchor="mm")
    res = im.rotate(-2.0, resample=Image.BICUBIC, expand=True)
    cache[key] = res
    return res


def compose_paper_split_screen(left_big: Image.Image, right_big: Image.Image, t: float) -> Image.Image:
    """Compose an @shreyesbagall-style vertical split-screen paper stage (e.g. confrontation / past vs comeback)."""
    half_w = W // 2
    l_crop = cover(left_big, int(W * 0.62), H).crop((int(W * 0.06), 0, int(W * 0.06) + half_w, H))
    r_crop = cover(right_big, int(W * 0.62), H).crop((int(W * 0.06), 0, int(W * 0.06) + (W - half_w), H))
    slide = min(1.0, t / 0.18)
    ease = 1.0 - (1.0 - slide) ** 3
    canvas = Image.new("RGB", (W, H), PAPER)
    lx = int(-(1.0 - ease) * 60)
    rx = half_w + int((1.0 - ease) * 60)
    canvas.paste(l_crop, (lx, 0))
    canvas.paste(r_crop, (rx, 0))
    d = ImageDraw.Draw(canvas)
    # Crisp cream cardstock vertical divider strip + subtle drop shadow
    d.rectangle([half_w - 10, 0, half_w - 5, H], fill=(35, 35, 42))
    d.rectangle([half_w - 6, 0, half_w + 6, H], fill=CREAM)
    return canvas


def clean_word(w):
    return w.replace("...", "").replace("\u2026", "").strip(",.").upper()


def chunk_words(words):
    n = len(words)
    if n <= 3:
        return [words]
    sizes, rem = [], n
    while rem > 0:
        if rem == 4:
            sizes.extend([2, 2]); rem = 0
        elif rem == 2:
            sizes.append(2); rem = 0
        else:
            sizes.append(3); rem -= 3
    out, idx = [], 0
    for s in sizes:
        out.append(words[idx:idx + s]); idx += s
    return out


def make_badge(words, active, cache):
    key = (tuple(words), active)
    if key in cache:
        return cache[key]
    sz = 102
    f = font(sz)
    space = 26
    while (sum(f.getlength(w) for w in words) + space * (len(words) - 1)) > 900 and sz > 64:
        sz -= 4; f = font(sz)
    widths = [f.getlength(w) for w in words]
    tw = sum(widths) + space * (len(words) - 1)
    bw, bh, cut = int(tw + 96), 168, 40
    im = Image.new("RGBA", (bw + 30, bh + 30), (0, 0, 0, 0))
    poly = [(10, 10), (10 + bw - cut, 10), (10 + bw, 10 + cut), (10 + bw, 10 + bh), (10, 10 + bh)]
    sh = Image.new("RGBA", im.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).polygon([(x + 6, y + 8) for x, y in poly], fill=(0, 0, 0, 120))
    im = Image.alpha_composite(im, sh.filter(ImageFilter.GaussianBlur(7)))
    d = ImageDraw.Draw(im)
    d.polygon(poly, fill=NAVY + (255,))
    y, x = 10 + bh - 18, 30
    while x < 10 + bw - 22:
        d.line([(x, y), (min(x + 18, 10 + bw - 22), y)], fill=CREAM + (200,), width=3); x += 30
    x = 10 + (bw - tw) / 2
    ty = 10 + bh / 2 - 8
    for idx, (w, wd) in enumerate(zip(words, widths)):
        col = YELLOW if idx == active else CREAM
        d.text((x, ty), w, font=f, fill=col, anchor="lm")
        if idx == active:
            d.rectangle([x, ty + 48, x + wd, ty + 57], fill=YELLOW)
        x += wd + space
    res = split_rgba(im)
    cache[key] = res
    return res


def make_bubble(text):
    f = font(84)
    tw = f.getlength(text)
    bw, bh = int(tw + 90), 148
    im = Image.new("RGBA", (bw + 40, bh + 80), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.ellipse([20, 14, 20 + bw, 14 + bh], fill=(0, 0, 0, 90))
    im = im.filter(ImageFilter.GaussianBlur(5))
    d = ImageDraw.Draw(im)
    d.polygon([(48, bh - 10), (90, bh + 8), (30, bh + 64)], fill=CREAM + (255,), outline=CHARCOAL, width=5)
    d.ellipse([14, 6, 14 + bw, 6 + bh], fill=CREAM + (255,), outline=CHARCOAL, width=5)
    d.polygon([(52, bh - 14), (88, bh + 2), (38, bh + 52)], fill=CREAM + (255,))
    d.text((14 + bw / 2, 6 + bh / 2 + 4), text, font=f, fill=CORAL, anchor="mm")
    return im


def render_board_frame(
    big,
    sc,
    t,
    dur,
    s_rgb,
    s_mask,
    bub_im,
    bcache,
    *,
    sub_beats=None,
    score_events=None,
    split_big=None,
    scene_idx=0,
    enable_dynamic_fx: bool = False,
):
    split_dur = float(sc.get("split_dur") or (1.28 if split_big is not None else 0.0))
    if split_big is not None and t < split_dur:
        fr = compose_paper_split_screen(split_big, big, t)
    else:
        fr = scene_art(
            big, t, dur,
            sub_beats=sub_beats,
            words=sc.get("words"),
            scene_idx=scene_idx,
            enable_dynamic_fx=enable_dynamic_fx,
        )

    # Compact documentary stamp high in the sky band (y = 13.5% H) so puppet heads & bats stay 100% unobstructed!
    k = min(1.0, t / 0.14)
    m = s_mask if k >= 0.999 else s_mask.point(lambda v: int(v * k))
    fr.paste(s_rgb, (int(W / 2 - s_rgb.width / 2), int(H * 0.135 - (1 - k) * 28 - s_rgb.height / 2)), m)

    # Pop-in @shreyesbagall die-cut paper scoreboard card whenever concrete match stats / sixes trigger!
    if score_events:
        active_ev = None
        for ev in score_events:
            if ev["t0"] <= t <= ev["t1"]:
                active_ev = ev
        if active_ev is not None:
            card_rgba = make_paper_scorecard(active_ev["header"], active_ev["big"], active_ev["sub"], bcache)
            dt_ev = max(0.0, t - active_ev["t0"])
            drop = min(1.0, dt_ev / 0.16)
            swing_deg = 7.5 * math.exp(-dt_ev * 9.0) * math.cos(dt_ev * 26.0)
            c_im = card_rgba if abs(swing_deg) < 0.25 else card_rgba.rotate(swing_deg, resample=Image.BILINEAR, expand=True)
            cx_pos = int(W * 0.79 - c_im.width / 2)
            cy_pos = int(H * 0.255 - (1.0 - drop) * 42 - c_im.height / 2)
            fr.paste(c_im.convert("RGB"), (cx_pos, cy_pos), c_im.getchannel("A"))

    words = sc["words"]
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
    b_rgb, b_mask = make_badge(labels, active, bcache)
    fr.paste(b_rgb, (int(W / 2 - b_rgb.width / 2), int(H * 0.79 - b_rgb.height / 2)), b_mask)

    if bub_im is not None and t >= 0.22:
        u = (t - 0.22) / 0.16
        sc_f = (1.0 if u > 2 else (0.6 + 0.55 * u if u < 1 else 1.15 - 0.15 * (u - 1))) * 0.9
        bim = bub_im if abs(sc_f - 1.0) <= 0.02 else bub_im.resize((max(1, int(bub_im.width * sc_f)), max(1, int(bub_im.height * sc_f))), Image.BILINEAR)
        fr.paste(bim.convert("RGB"), (int(W * 0.70 - bim.width / 2), int(H * 0.355 - bim.height / 2)), bim.getchannel("A"))
    return fr


def smooth(x):
    return x * x * x * (x * (x * 6 - 15) + 10)


def whip(prev, cur, p):
    a, b = np.asarray(prev), np.asarray(cur)
    seam = np.full((H, 12, 3), 236, np.uint8); seam[:, 9:] = 120
    strip = np.concatenate([a, seam, b], axis=1)
    off = int(smooth(p) * (W + 12))
    win = strip[:, off:off + W].astype(np.uint16)
    k, step = 5, max(1, int(11 * math.sin(math.pi * p)))
    acc = win.copy()
    for j in range(1, k):
        acc += np.roll(win, j * step, axis=1)
    return Image.fromarray((acc // k).astype(np.uint8))


def torn(prev, cur, p, tid):
    r = random.Random(tid)
    pts = np.cumsum([r.uniform(-14, 14) for _ in range(H // 24 + 2)])
    pts = np.clip(pts - pts.mean(), -40, 40)
    jag = np.interp(np.arange(H), np.arange(len(pts)) * 24, pts)
    edge = smooth(p) * (W + 160) - 80 + jag
    X, E = np.arange(W)[None, :], edge[:, None]
    a, b = np.asarray(prev).copy(), np.asarray(cur)
    out = np.where((X < E)[..., None], b, a)
    out[(X >= E) & (X < E + 16)] = (252, 250, 245)
    sh = (X >= E + 16) & (X < E + 30)
    out[sh] = (out[sh] * 0.65).astype(np.uint8)
    return Image.fromarray(out)


def scroll(prev, cur, p):
    a, b = np.asarray(prev), np.asarray(cur)
    seam = np.full((12, W, 3), 236, np.uint8); seam[9:] = 120
    strip = np.concatenate([a, seam, b], axis=0)
    off = int(smooth(p) * (H + 12))
    return Image.fromarray(strip[off:off + H])


def draw_flecks(img, T):
    d = ImageDraw.Draw(img)
    for f in FLECKS:
        x = (f["x"] + f["vx"] * T) % (W + 40) - 20
        y = (f["y"] + f["vy"] * T) % (H + 40) - 20
        a = f["r"] + f["vr"] * T
        pts = [(x + f["s"] * math.cos(a + k * 2 * math.pi / f["n"]) * (1 if k % 2 else 0.7),
                y + f["s"] * math.sin(a + k * 2 * math.pi / f["n"])) for k in range(f["n"])]
        d.polygon([(px + 2, py + 3) for px, py in pts], fill=(30, 24, 20))
        d.polygon(pts, fill=f["c"])
    return img


def render_one_scene_worker(task: dict) -> str:
    i, sc, prev_sc = task["i"], task["sc"], task["prev_sc"]
    n, prev_n, g0 = task["n"], task["prev_n"], task["g0"]
    panels_dir, clips_dir = task["panels_dir"], task["clips_dir"]

    enable_fx = bool(sc.get("dynamic_fx", False))
    bcache = {}
    big = load_panel_big(
        sc["panel_idx"], sc.get("zoom", 1.0), bool(sc.get("flip")), sc.get("grade", ""), panels_dir,
        max_push=1.18 if enable_fx else 1.045,
    )
    sub_beats = detect_sub_beats(sc) if enable_fx else None
    score_events = extract_scorecard_events(sc) if bool(sc.get("show_scorecards", False)) else None
    s_rgb, s_mask = torn_strip(sc["top_strip"])
    bub_txt = (sc.get("bubble") or "").strip().upper()
    bub_im = make_bubble(bub_txt) if bub_txt else None

    # Only use split-screen when a scene explicitly sets `split_panel_idx` (never auto-jam unrelated scenes!)
    split_idx = sc.get("split_panel_idx")
    split_big = None
    if split_idx is not None and (
        os.path.exists(os.path.join(panels_dir, f"p{int(split_idx)}.png"))
        or os.path.exists(os.path.join(panels_dir, f"p{int(split_idx)}.jpg"))
    ):
        split_big = load_panel_big(int(split_idx), 1.0, False, "", panels_dir, max_push=1.045)

    prev_last = None
    if i > 0 and prev_sc is not None:
        prev_fx = bool(prev_sc.get("dynamic_fx", False))
        p_big = load_panel_big(
            prev_sc["panel_idx"], prev_sc.get("zoom", 1.0), bool(prev_sc.get("flip")), prev_sc.get("grade", ""),
            panels_dir, max_push=1.18 if prev_fx else 1.045,
        )
        p_beats = detect_sub_beats(prev_sc) if prev_fx else None
        p_scores = extract_scorecard_events(prev_sc) if bool(prev_sc.get("show_scorecards", False)) else None
        ps_rgb, ps_mask = torn_strip(prev_sc["top_strip"])
        pb_txt = (prev_sc.get("bubble") or "").strip().upper()
        pb_im = make_bubble(pb_txt) if pb_txt else None
        prev_last = render_board_frame(
            p_big, prev_sc, (prev_n - 1) / FPS, prev_sc["dur"], ps_rgb, ps_mask, pb_im, bcache,
            sub_beats=p_beats, score_events=p_scores, scene_idx=i - 1, enable_dynamic_fx=prev_fx,
        )

    out_clip = os.path.join(clips_dir, f"seg_{i:02d}.mp4")
    ff = subprocess.Popen(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
         "-r", str(FPS), "-i", "-", "-vf", "cas=0.38",
         "-c:v", "libx264", "-preset", "medium", "-crf", "15",
         "-maxrate", "10000k", "-bufsize", "20000k",
         "-pix_fmt", "yuv420p", "-profile:v", "high", "-level", "4.1", out_clip],
        stdin=subprocess.PIPE,
    )
    dur = sc["dur"]
    for f in range(n):
        t = f / FPS
        fr = render_board_frame(
            big, sc, t, dur, s_rgb, s_mask, bub_im, bcache,
            sub_beats=sub_beats, score_events=score_events, split_big=split_big, scene_idx=i,
            enable_dynamic_fx=enable_fx,
        )
        if i > 0 and f < TR and prev_last is not None:
            p = (f + 1) / (TR + 1)
            kind = (i - 1) % 3
            fr = whip(prev_last, fr, p) if kind == 0 else torn(prev_last, fr, p, i) if kind == 1 else scroll(prev_last, fr, p)
        fr = draw_flecks(fr, (g0 + f) / FPS)
        ff.stdin.write(fr.tobytes())
    ff.stdin.close()
    if ff.wait() != 0:
        raise RuntimeError(f"ffmpeg failed on scene {i}")
    return out_clip


def _upload_to_drive(mp4_path: Path, page_key: str, title: str) -> str:
    from googleapiclient.http import MediaFileUpload
    from src.config import load_config
    from src.drive import DriveClient

    cfg = load_config(str(REPO_ROOT / "config.yaml"))
    pc = cfg.pages.get(page_key)
    if not pc or not pc.folder_id:
        raise RuntimeError(f"Page '{page_key}' has no Drive folder_id configured")
    sa_info = cfg.google_sa_info
    if sa_info is None:
        sa_path = REPO_ROOT / os.environ.get("GOOGLE_SERVICE_ACCOUNT_FILE", "service_account.json")
        sa_info = json.loads(sa_path.read_text(encoding="utf-8"))
    drive = DriveClient(sa_info)
    slug = re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_")[:40] or "puppet_reel"
    fname = f"{datetime.now():%Y-%m-%d_%H%M}_{slug}.mp4"
    media = MediaFileUpload(str(mp4_path), mimetype="video/mp4", resumable=True)
    created = drive.svc.files().create(
        body={"name": fname, "parents": [pc.folder_id]},
        media_body=media, fields="id", supportsAllDrives=True,
    ).execute()
    return created["id"]


def synthesize_emotional_bgm(
    duration_s: float,
    out_wav: Path,
    *,
    transition_times: list[float] | None = None,
    power_beat_times: list[float] | None = None,
    sr: int = 44100,
) -> Path:
    """Synthesize a warm, copyright-free emotional felt-piano + cello strings bed (Am -> F -> C -> G)
    plus subtle paper-whoosh SFX on scene transitions so dry voiceovers gain cinematic retention & shares."""
    total_n = int(math.ceil((max(duration_s, 1.0) + 1.0) * sr))
    mix = np.zeros(total_n, dtype=np.float32)

    chords = [
        [110.00, 164.81, 220.00, 261.63, 329.63],  # Am
        [87.31,  130.81, 174.61, 220.00, 261.63],  # F
        [130.81, 196.00, 261.63, 329.63, 392.00],  # C
        [98.00,  146.83, 196.00, 246.94, 293.66],  # G
    ]
    bass_roots = [55.00, 43.65, 65.41, 49.00]
    bar_s = 2.55
    n_bars = int(math.ceil((duration_s + 0.5) / bar_s))

    for b in range(n_bars):
        chord = chords[b % len(chords)]
        t0 = b * bar_s
        progress = t0 / max(duration_s, 1.0)
        i0 = int(t0 * sr)
        bar_n = min(int((bar_s + 0.7) * sr), total_n - i0)
        if bar_n <= 0:
            break
        tb = np.arange(bar_n, dtype=np.float32) / sr
        pad_env = np.maximum(0.0, np.sin(np.clip(tb / (bar_s + 0.6), 0.0, 1.0) * math.pi)) ** 1.25
        pad = np.zeros(bar_n, dtype=np.float32)
        for f_hz, amp in [(chord[0], 0.34), (chord[1], 0.24), (chord[3], 0.18)]:
            vib = 1.0 + 0.0020 * np.sin(2.0 * math.pi * 4.5 * tb)
            phase = 2.0 * math.pi * f_hz * np.cumsum(vib) / sr
            pad += amp * (0.74 * np.sin(phase) + 0.18 * np.sin(2 * phase) + 0.08 * np.sin(3 * phase))
        swell = 0.72 + 0.44 * min(1.0, max(0.0, (progress - 0.42) / 0.45))
        mix[i0 : i0 + bar_n] += pad * pad_env * 0.30 * swell

        arp = [chord[2], chord[3], chord[4], chord[3]]
        step_s = bar_s / len(arp)
        for ni, nf in enumerate(arp):
            ns = int((t0 + ni * step_s) * sr)
            nl = min(int(1.6 * sr), total_n - ns)
            if nl <= 0:
                continue
            tn = np.arange(nl, dtype=np.float32) / sr
            attack = np.minimum(1.0, tn / 0.018)
            decay = np.exp(-tn * 2.4)
            tone = (
                0.76 * np.sin(2 * math.pi * nf * tn)
                + 0.18 * np.sin(2 * math.pi * (nf * 2.0) * tn) * np.exp(-tn * 4.0)
                + 0.06 * np.sin(2 * math.pi * (nf * 3.0) * tn) * np.exp(-tn * 6.5)
            )
            mix[ns : ns + nl] += tone * attack * decay * 0.22 * swell

        # Climax emotional lift during final 35% of the Reel (soaring violin/bell + deep bass pulse!)
        if progress >= 0.65:
            lift = min(1.0, (progress - 0.65) / 0.22)
            # Subtle deep cinematic bass pulse (55 -> 43.65 -> 65.41 -> 49 Hz)
            bf = bass_roots[b % len(bass_roots)]
            b_env = np.minimum(1.0, tb / 0.08) * np.exp(-tb * 0.75)
            mix[i0 : i0 + bar_n] += (0.85 * np.sin(2 * math.pi * bf * tb) + 0.15 * np.sin(4 * math.pi * bf * tb)) * b_env * (0.28 * lift)
            # Soaring octave-higher warm violin/bell counter-melody on beats 1 & 3
            for beat_i, mf in [(0, chord[4] * 2.0), (2, chord[3] * 2.0)]:
                ms = int((t0 + beat_i * step_s) * sr)
                ml = min(int(1.55 * sr), total_n - ms)
                if ml <= 0:
                    continue
                tm = np.arange(ml, dtype=np.float32) / sr
                m_vib = 1.0 + 0.0028 * np.sin(2.0 * math.pi * 5.2 * tm)
                m_ph = 2.0 * math.pi * mf * np.cumsum(m_vib) / sr
                m_env = np.minimum(1.0, tm / 0.09) * np.exp(-tm * 1.45)
                mel = 0.72 * np.sin(m_ph) + 0.20 * np.sin(2 * m_ph) + 0.08 * np.sin(3 * m_ph)
                mix[ms : ms + ml] += mel * m_env * (0.16 * lift)

    # Gentle warm hall reverb
    rev = mix.copy()
    for delay_ms, gain in [(90, 0.24), (185, 0.14), (295, 0.08)]:
        d = int(sr * delay_ms / 1000.0)
        if d < total_n:
            rev[d:] += mix[:-d] * gain

    # Subtle warm distant stadium crowd cheer swell on the final 30% triumph/reveal (goosebumps immersion!)
    crowd_start = int(duration_s * 0.70 * sr)
    crowd_end = min(total_n, int(duration_s * sr))
    if crowd_end - crowd_start > sr // 2:
        c_n = crowd_end - crowd_start
        c_rng = np.random.default_rng(2026)
        raw_c = c_rng.normal(0.0, 1.0, c_n).astype(np.float32)
        # Warm mid-band vocal crowd texture (low-pass smooth minus deep rumble)
        k_lp = np.ones(25, dtype=np.float32) / 25.0
        k_sub = np.ones(95, dtype=np.float32) / 95.0
        lp = np.convolve(np.convolve(raw_c, k_lp, mode="same"), k_lp, mode="same")
        sub = np.convolve(raw_c, k_sub, mode="same")
        crowd = lp - 0.7 * sub
        c_max = float(np.max(np.abs(crowd))) or 1.0
        tc = np.linspace(0.0, 1.0, c_n, dtype=np.float32)
        c_env = np.minimum(1.0, tc / 0.28) * np.minimum(1.0, (1.0 - tc) / 0.16)
        rev[crowd_start:crowd_end] += (crowd / c_max) * c_env * 0.11

    # Subtle tactile paper-flip whoosh SFX right on scene cuts (keeps viewer alertness high!)
    if transition_times:
        rng = np.random.default_rng(1337)
        w_n = int(0.16 * sr)
        tw = np.arange(w_n, dtype=np.float32) / sr
        w_env = np.maximum(0.0, np.sin(math.pi * tw / 0.16)) ** 1.8
        noise = rng.normal(0.0, 1.0, w_n).astype(np.float32)
        # Soft low-pass smoothing (3-pass moving average) for warm paper rustle instead of harsh hiss
        k = np.ones(11, dtype=np.float32) / 11.0
        for _ in range(3):
            noise = np.convolve(noise, k, mode="same")
        whoosh = (noise / (float(np.max(np.abs(noise))) or 1.0)) * w_env * 0.16
        for ts in transition_times:
            i0 = max(0, int((ts - 0.04) * sr))
            i1 = min(total_n, i0 + w_n)
            if i1 > i0:
                rev[i0:i1] += whoosh[: i1 - i0]

    # Crisp wooden cricket-bat knock / tactile paper-thump transient on power beats ("Chhakka!", "50!", "Naam!")
    if power_beat_times:
        k_n = int(0.095 * sr)
        tk = np.arange(k_n, dtype=np.float32) / sr
        wood_knock = (
            0.70 * np.sin(2.0 * np.pi * 185.0 * tk) * np.exp(-tk * 42.0)
            + 0.30 * np.sin(2.0 * np.pi * 620.0 * tk) * np.exp(-tk * 85.0)
        ) * 0.24
        for pt in power_beat_times:
            i0 = max(0, int(pt * sr))
            i1 = min(total_n, i0 + k_n)
            if i1 > i0:
                rev[i0:i1] += wood_knock[: i1 - i0]

    peak = float(np.max(np.abs(rev))) or 1.0
    pcm = np.clip((rev / peak) * 0.85 * 32767.0, -32767, 32767).astype(np.int16)
    stereo = np.column_stack([pcm, pcm]).ravel()
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(stereo.tobytes())
    return out_wav


def mix_voice_with_bgm(
    voice_wav: Path,
    duration_s: float,
    out_wav: Path,
    *,
    transition_times: list[float] | None = None,
    power_beat_times: list[float] | None = None,
    bgm_volume: float = 0.28,
) -> Path:
    """Mix synthesized emotional BGM cleanly underneath the voiceover (normalize=0 so BGM stays warm & audible!)."""
    bgm_wav = out_wav.with_name(out_wav.stem + "_bgm_raw.wav")
    synthesize_emotional_bgm(duration_s, bgm_wav, transition_times=transition_times, power_beat_times=power_beat_times)
    fade_out_st = max(0.8, duration_s - 1.5)
    subprocess.run(
        [
            "ffmpeg", "-y", "-loglevel", "error",
            "-i", str(voice_wav),
            "-i", str(bgm_wav),
            "-filter_complex",
            f"[0:a]volume=1.00[vo];[1:a]volume={bgm_volume:.2f},afade=t=in:st=0:d=0.9,afade=t=out:st={fade_out_st:.2f}:d=1.4[bg];"
            "[vo][bg]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,alimiter=limit=0.94[aout]",
            "-map", "[aout]", "-ar", "48000", "-ac", "2", str(out_wav),
        ],
        check=True,
    )
    bgm_wav.unlink(missing_ok=True)
    return out_wav


def main(argv=None) -> int:
    t0 = time.time()
    load_dotenv(REPO_ROOT / ".env")
    ap = argparse.ArgumentParser(description="Slice 2x2 grids, render reel, notify Telegram, optionally upload to Drive.")
    ap.add_argument("--work-dir", default=str(HERE / "out"))
    ap.add_argument("--page", default="", help="Config page key for --upload-drive")
    ap.add_argument("--upload-drive", action="store_true", help="Upload finished MP4 to the page's Google Drive folder")
    ap.add_argument("--no-send", action="store_true")
    args = ap.parse_args(argv)

    work_dir = Path(args.work_dir).resolve()
    panels_dir = work_dir / "panels"
    clips_dir = work_dir / "clips"
    panels_dir.mkdir(parents=True, exist_ok=True)
    clips_dir.mkdir(parents=True, exist_ok=True)

    grids_json = work_dir / "grids.json"
    if grids_json.exists():
        gmap = json.loads(grids_json.read_text(encoding="utf-8"))
        for g_str, g_path in gmap.items():
            rp = resolve_grid_path(g_path)
            if rp and os.path.exists(rp):
                slice_2x2_grid(rp, int(g_str), str(panels_dir))
        existing = [k for k in range(16) if (panels_dir / f"p{k}.jpg").exists()]
        for k in range(16):
            p_k = panels_dir / f"p{k}.jpg"
            if not p_k.exists() and existing:
                nearest = min(existing, key=lambda e: abs(e - k))
                Image.open(panels_dir / f"p{nearest}.jpg").save(p_k, quality=94)

    tl = json.loads((work_dir / "timeline.json").read_text(encoding="utf-8"))
    scenes = tl["scenes"]
    page_key = args.page.strip() or str(tl.get("page") or "")

    cum_t, prev_f = 0.0, 0
    frame_counts, start_frames = [], []
    for sc in scenes:
        start_frames.append(prev_f)
        cum_t += sc["dur"]
        cur_f = int(round(cum_t * FPS))
        frame_counts.append(max(1, cur_f - prev_f))
        prev_f = cur_f

    tasks = [
        {
            "i": i, "sc": sc, "prev_sc": scenes[i - 1] if i > 0 else None,
            "n": frame_counts[i], "prev_n": frame_counts[i - 1] if i > 0 else 0,
            "g0": start_frames[i], "panels_dir": str(panels_dir), "clips_dir": str(clips_dir),
        }
        for i, sc in enumerate(scenes)
    ]

    workers = min(8, os.cpu_count() or 4)
    with ProcessPoolExecutor(max_workers=workers) as ex:
        seg_files = list(ex.map(render_one_scene_worker, tasks))

    concat_txt = clips_dir / "concat.txt"
    concat_txt.write_text("\n".join(f"file '{sf}'" for sf in seg_files) + "\n", encoding="utf-8")

    total_dur = sum(frame_counts) / float(FPS)
    trans_times = [sf / float(FPS) for sf in start_frames[1:]]
    power_times: list[float] = []
    for sf, sc in zip(start_frames, scenes):
        if bool(sc.get("dynamic_fx", False)):
            sc_t0 = sf / float(FPS)
            for b in detect_sub_beats(sc):
                if b.get("power"):
                    power_times.append(sc_t0 + float(b["t0"]))
                elif b["t0"] > 0.05:
                    trans_times.append(sc_t0 + float(b["t0"]))
    mixed_audio = mix_voice_with_bgm(
        work_dir / "voice_track.wav",
        total_dur,
        work_dir / "voice_with_bgm.wav",
        transition_times=sorted(trans_times),
        power_beat_times=sorted(power_times),
    )

    out_mp4 = work_dir / "final_puppet_reel.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(concat_txt),
         "-i", str(mixed_audio),
         "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", str(out_mp4)],
        check=True,
    )
    print(f"MULTIPROCESS RENDER DONE ({total_dur:.1f}s reel + emotional BGM) in {time.time() - t0:.1f}s -> {out_mp4}")

    qa_jpg = work_dir / "qa_strip.jpg"
    tot_f = sum(frame_counts)
    picks = [max(10, int(tot_f * r)) for r in (0.06, 0.22, 0.40, 0.58, 0.76, 0.92)]
    sel = "+".join(f"eq(n\\,{p})" for p in picks)
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", str(out_mp4),
         "-vf", f"select='{sel}',scale=360:640,tile=6x1", "-frames:v", "1", "-fps_mode", "vfr", str(qa_jpg)],
        check=True,
    )

    drive_id = ""
    if args.upload_drive and page_key:
        drive_id = _upload_to_drive(out_mp4, page_key, tl.get("title", "puppet_reel"))
        print(f"DRIVE UPLOADED ({page_key}): https://drive.google.com/file/d/{drive_id}/view")

    if not args.no_send:
        token = os.environ["TELEGRAM_BOT_TOKEN"]
        chat_id = os.environ["TELEGRAM_USER_ID"]
        drive_line = f"\n📥 Drive queued: https://drive.google.com/file/d/{drive_id}/view" if drive_id else ""
        cap = f"🎭 {tl.get('title', 'Paper-Puppet Reel')}\n{total_dur:.1f}s • 1080x1920 • {len(scenes)} scenes{drive_line}"
        with open(out_mp4, "rb") as f:
            r = requests.post(
                f"https://api.telegram.org/bot{token}/sendVideo",
                data={"chat_id": chat_id, "caption": cap, "supports_streaming": "true",
                      "width": 1080, "height": 1920, "duration": int(round(total_dur))},
                files={"video": ("puppet_reel.mp4", f, "video/mp4")},
                timeout=240,
            )
        print("TELEGRAM:", r.status_code, r.json().get("ok"), r.json().get("description", ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
