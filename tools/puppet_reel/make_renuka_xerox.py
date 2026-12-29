"""Render the 22-shot 46s 3-Act Mini-Movie Renuka Singh Thakur Reel (`make_renuka_xerox.py`).

Implements the full `Dhc_UnyBqo7` (Mithali Raj 46.16s) Xerox blueprint via `xerox_engine.py`:
  - 22 bespoke literal visual metaphors (~2.1s/shot)
  - Built-in metaphors: `draw_split_crossroads` (S06), `draw_memorial_diya_rain` (S10),
    `draw_empty_trophy_shelf` (S17), `draw_marquee_reveal_arch` (S21),
    `draw_speech_bubble` (S05, S18), `draw_rain_overlay` (S10, S16), `blend_night_to_sunrise` (S22)
  - Strict NO-SPOILER discipline: ZERO name, surname, or jersey `#10` before S21!
  - Ultra-fast 1-3 word yellow `#F3D320` top banners, ZERO in-video "BHEJO"/"SAVE"/"FOLLOW" begging
  - Seamless Karplus-Strong acoustic guitar + vocal-hum ballad BGM with `sad_windows` (-3.6 dB)
    and `twist_s` (+3.5 dB swell), mastered to -14.1 LUFS / LRA 3.4 LU / <1% dead air!

Outputs:
  - tools/puppet_reel/out/renuka_xerox/Jersey_Unfolded_14_Renuka_Thakur_Xerox.mp4
  - tools/puppet_reel/out/renuka_xerox/our_contact_sheet_1.png (S01..S12)
  - tools/puppet_reel/out/renuka_xerox/our_contact_sheet_2.png (S13..S22)
"""
from __future__ import annotations

import json
import math
import os
import random
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import tools.puppet_reel.xerox_engine as xe  # noqa: E402
from tools.puppet_reel.xerox_engine import (  # noqa: E402
    ACTIVE_RED,
    ARCH_GOLD,
    FPS,
    GRASS_GREEN,
    H,
    INDIA_BLUE,
    INDIA_ORANGE,
    INK,
    PITCH_TAN,
    SKIN_TAN,
    TR_FRAMES,
    W,
    YELLOW_STRIP,
    apply_cinema_drift,
    apply_overlays,
    apply_paper_emboss,
    blend_night_to_sunrise,
    draw_cricket_pitch,
    draw_dust_motes,
    draw_empty_trophy_shelf,
    draw_floodlight,
    draw_glow_disc,
    draw_ink_rect,
    draw_marquee_reveal_arch,
    draw_memorial_diya_rain,
    draw_mood_vignette,
    draw_paper_cloud,
    draw_polka_crowd,
    draw_puppet,
    draw_rain_overlay,
    draw_sparkle,
    draw_speech_bubble,
    draw_split_crossroads,
    draw_spotlight_cone,
    ease_out_back,
    get_font,
    make_gradient,
    measure_audio_dead_air,
    mix_xerox_audio,
    slice_2x2_heads,
    xerox_torn_wipe,
)

# Register Renuka-specific outfits (ZERO #10 before S21!)
xe.OUTFITS.update({
    "rn_india_plain": {"top": INDIA_BLUE, "accent": INDIA_ORANGE, "pants": INDIA_BLUE, "num": "", "pads": False},
    "rn_india_10":    {"top": INDIA_BLUE, "accent": INDIA_ORANGE, "pants": INDIA_BLUE, "num": "10", "pads": False},
    "rn_academy":     {"top": (56, 152, 148), "accent": (244, 240, 232), "pants": (62, 74, 96), "num": "", "pads": False},
    "rn_rehab":       {"top": (122, 132, 152), "accent": (88, 96, 114), "pants": (58, 66, 86), "num": "", "pads": False},
    "rn_child":       {"top": (248, 212, 62), "accent": (228, 126, 46), "pants": (244, 238, 224), "num": "", "pads": False},
    "rn_dad":         {"top": (78, 148, 126), "accent": (244, 238, 224), "pants": (72, 76, 92), "num": "", "pads": False},
    "rn_mom":         {"top": (196, 82, 118), "accent": (246, 206, 92), "pants": (146, 56, 88), "num": "", "pads": False},
    "rn_uncle":       {"top": (228, 146, 62), "accent": (248, 244, 236), "pants": (74, 78, 94), "num": "", "pads": False},
    "rn_coach":       {"top": (58, 96, 168), "accent": (244, 240, 232), "pants": (64, 70, 88), "num": "", "pads": False},
    "rn_bro":         {"top": (236, 98, 82), "accent": (196, 62, 54), "pants": (64, 88, 132), "num": "", "pads": False},
    "rn_aus":         {"top": (248, 218, 42), "accent": (46, 136, 72), "pants": (248, 218, 42), "num": "", "pads": False},
})

WORK_DIR = HERE / "out" / "renuka_xerox"
RAW_HEADS = WORK_DIR / "heads_raw"
CUT_HEADS = WORK_DIR / "heads_cut"
CLIPS_DIR = WORK_DIR / "clips"
OUT_MP4 = WORK_DIR / "Jersey_Unfolded_14_Renuka_Thakur_Xerox.mp4"

DRIFT_MODE = {
    1: "push", 2: "pull", 3: "push", 4: "push", 5: "push", 6: "push_deep",
    7: "push_deep", 8: "push", 9: "push_deep", 10: "push_deep", 11: "push", 12: "push_deep",
    13: "push", 14: "pull", 15: "push_deep", 16: "push_deep", 17: "push_deep",
    18: "pull", 19: "push", 20: "pull", 21: "pull", 22: "pull",
}

_RND = random.Random(1025)
CONF_COLS = [(248, 212, 54), (242, 92, 68), (53, 108, 249), (248, 246, 242), (76, 198, 128), (192, 118, 232)]
CONFETTI = [(_RND.uniform(20, W - 20), _RND.uniform(-300, H), _RND.uniform(190, 380), _RND.uniform(12, 22), _RND.choice(CONF_COLS), _RND.uniform(0, 6.28)) for _ in range(44)]
STARS = [(_RND.uniform(30, W - 30), _RND.uniform(40, 820), _RND.uniform(2, 5)) for _ in range(44)]


def load_renuka_heads() -> dict[str, Image.Image]:
    CUT_HEADS.mkdir(parents=True, exist_ok=True)
    bank: dict[str, Image.Image] = {}
    j_cut = HERE / "out" / "jemimah_xerox" / "heads_cut"
    v_cut = HERE / "out" / "virat_xerox" / "heads_cut"
    sheets = [
        (RAW_HEADS / "hero_adult_2x2.png", ("hero_smile", "hero_sad", "hero_cry", "hero_joy")),
        (RAW_HEADS / "family_2x2.png", ("child_smile", "dad_warm", "mom_warm", "uncle_warm")),
        (RAW_HEADS / "cast_2x2.png", ("coach_warm", "mate_smile", "aus_stern", "bro_smile")),
    ]
    fallback_map = {
        "child_smile": j_cut / "child_smile.png",
        "dad_warm": j_cut / "dad_young.png",
        "mom_warm": j_cut / "mom_concern.png",
        "uncle_warm": j_cut / "dad_old.png",
        "coach_warm": j_cut / "coach.png",
        "mate_smile": j_cut / "mate_braid.png",
        "aus_stern": j_cut / "aus_stern.png",
        "bro_smile": v_cut / "kid_smile.png",
    }
    for path, keys in sheets:
        if all((CUT_HEADS / f"{k}.png").exists() for k in keys):
            for k in keys:
                bank[k] = Image.open(CUT_HEADS / f"{k}.png").convert("RGBA")
        elif path.exists():
            cut = slice_2x2_heads(path, keys, target_h=360)
            for k, im in cut.items():
                im.save(CUT_HEADS / f"{k}.png")
                bank[k] = im
        else:
            for k in keys:
                fp = fallback_map.get(k)
                if fp and fp.exists():
                    im = Image.open(fp).convert("RGBA")
                    im.save(CUT_HEADS / f"{k}.png")
                    bank[k] = im
    # Extra adult teammate head for S20 variety (avoid twin look!)
    mp_path = j_cut / "mate_pony.png"
    if mp_path.exists():
        bank["mate_pony"] = Image.open(mp_path).convert("RGBA")
    return bank


def draw_stars(d: ImageDraw.ImageDraw, t: float, alpha: int = 210):
    for i, (sx, sy, sr) in enumerate(STARS):
        r = max(1.5, sr * (0.65 + 0.35 * math.sin(t * 2.8 + i * 1.1)))
        d.ellipse([sx - r, sy - r, sx + r, sy + r], fill=(255, 250, 224, alpha))


def draw_confetti(d: ImageDraw.ImageDraw, t: float):
    for x, y0, spd, sz, col, ph in CONFETTI:
        yy = (y0 + t * spd) % (H + 260) - 120
        xx = x + math.sin(t * 2.4 + ph) * 28
        ang = t * 2.2 + ph
        dx, dy = math.cos(ang) * sz, math.sin(ang) * sz * 0.55
        d.polygon([(xx - dx, yy - dy), (xx + dy, yy - dx * 0.4), (xx + dx, yy + dy), (xx - dy, yy + dx * 0.4)], fill=col, outline=INK, width=1)


def draw_firework(d: ImageDraw.ImageDraw, cx: float, cy: float, t: float, phase: float, col=(255, 226, 98)):
    u = ((t * 0.85 + phase) % 1.0)
    rad = 28 + u * 165
    fade = max(0.0, 1.0 - max(0.0, u - 0.55) / 0.45)
    if fade <= 0.05:
        return
    c_rgba = col + (int(255 * fade),)
    for k in range(14):
        a = k * (2 * math.pi / 14)
        d.line([(cx + math.cos(a) * rad * 0.45, cy + math.sin(a) * rad * 0.45), (cx + math.cos(a) * rad, cy + math.sin(a) * rad)], fill=c_rgba, width=6)


def draw_himachal_bg(canvas: Image.Image, sky_top, sky_bot, *, night: bool = False, houses: bool = True, t: float = 0.0):
    canvas.paste(make_gradient(sky_top, sky_bot), (0, 0))
    d = ImageDraw.Draw(canvas, "RGBA")
    if night:
        draw_stars(d, t, alpha=195)
    else:
        draw_paper_cloud(d, 230 + math.sin(t * 0.5) * 14, 520, sc=0.92)
        draw_paper_cloud(d, 835 - math.sin(t * 0.4) * 14, 460, sc=0.80)
    # Distant snowy mountain peaks
    far_col = (68, 78, 120) if night else (152, 174, 212)
    snow_col = (212, 218, 238) if night else (252, 250, 246)
    peaks = [(0, 1180), (190, 740), (390, 980), (610, 680), (860, 960), (1080, 760), (1080, 1340), (0, 1340)]
    d.polygon(peaks, fill=far_col, outline=INK, width=4)
    # Snow caps
    d.polygon([(190, 740), (125, 885), (170, 868), (210, 895), (255, 875)], fill=snow_col, outline=INK, width=3)
    d.polygon([(610, 680), (528, 860), (582, 836), (628, 870), (694, 845)], fill=snow_col, outline=INK, width=3)
    # Mid pine hills
    hill_col = (44, 68, 66) if night else (92, 152, 102)
    d.polygon([(0, 1080), (280, 960), (620, 1090), (920, 975), (1080, 1060), (1080, 1380), (0, 1380)], fill=hill_col, outline=INK, width=4)
    # Simple village houses with red slanted roofs
    if houses:
        for hx, hy, hw in ((130, 1110, 112), (830, 1080, 108)):
            h_fill = (106, 98, 112) if night else (244, 232, 206)
            r_fill = (142, 62, 58) if night else (218, 78, 56)
            d.rectangle([hx, hy, hx + hw, hy + 72], fill=h_fill, outline=INK, width=3)
            d.polygon([(hx - 14, hy + 4), (hx + hw / 2, hy - 42), (hx + hw + 14, hy + 4)], fill=r_fill, outline=INK, width=3)
            w_col = (255, 224, 128) if night else (112, 168, 212)
            d.rectangle([hx + 22, hy + 20, hx + 48, hy + 46], fill=w_col, outline=INK, width=2)
    # Ground terrace path
    g_col = (56, 62, 72) if night else (196, 174, 128)
    d.rectangle([0, 1265, W, H], fill=g_col, outline=INK, width=4)


def draw_cloth_ball(d: ImageDraw.ImageDraw, cx: float, cy: float, r: float = 28):
    """Stitched colorful homemade cloth ball ('kapde ki ball') — opening & closing motif!"""
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(238, 214, 182), outline=INK, width=4)
    d.pieslice([cx - r, cy - r, cx + r, cy + r], start=20, end=155, fill=(214, 78, 66), outline=INK, width=3)
    d.pieslice([cx - r, cy - r, cx + r, cy + r], start=200, end=330, fill=(62, 134, 214), outline=INK, width=3)
    # Crossed stitch threads
    d.line([(cx - r * 0.65, cy - r * 0.1), (cx + r * 0.65, cy + r * 0.12)], fill=(250, 246, 236), width=3)
    d.line([(cx - r * 0.4, cy - r * 0.5), (cx + r * 0.4, cy + r * 0.5)], fill=INK, width=2)


def draw_red_ball(d: ImageDraw.ImageDraw, cx: float, cy: float, r: float = 24):
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(208, 42, 42), outline=INK, width=4)
    d.arc([cx - r * 0.72, cy - r * 0.72, cx + r * 0.72, cy + r * 0.72], start=210, end=330, fill=(252, 246, 232), width=3)


def draw_wooden_stumps(d: ImageDraw.ImageDraw, cx: float, bot_y: float, h: float = 230, scatter: float = 0.0):
    for idx, ox in enumerate((-34, 0, 34)):
        tilt = scatter * (idx - 1) * 0.9
        x0, x1 = cx + ox - 8, cx + ox + 8
        if abs(tilt) > 0.1:
            d.polygon([
                (x0 + tilt * 65, bot_y - h + abs(tilt) * 24),
                (x1 + tilt * 65, bot_y - h + abs(tilt) * 24),
                (x1 + tilt * 12, bot_y),
                (x0 + tilt * 12, bot_y),
            ], fill=(214, 176, 112), outline=INK, width=4)
        else:
            draw_ink_rect(d, [x0, bot_y - h, x1, bot_y], fill=(214, 176, 112), width=4, radius=4)
    if abs(scatter) < 0.1:
        draw_ink_rect(d, [cx - 38, bot_y - h - 12, cx - 2, bot_y - h + 2], fill=(196, 156, 94), width=3, radius=3)
        draw_ink_rect(d, [cx + 2, bot_y - h - 12, cx + 38, bot_y - h + 2], fill=(196, 156, 94), width=3, radius=3)


def draw_stadium_bg(canvas: Image.Image, sky_top, sky_bot, sky_mid=None, *, lights: bool = True, seed: int = 7, t: float = 0.0):
    canvas.paste(make_gradient(sky_top, sky_bot, sky_mid, 0.55), (0, 0))
    d = ImageDraw.Draw(canvas, "RGBA")
    if lights:
        draw_floodlight(d, 155, 590, 990)
        draw_floodlight(d, 925, 590, 990)
        draw_spotlight_cone(d, 155, 650, 440, 1460, 45, 290, alpha=22)
        draw_spotlight_cone(d, 925, 650, 640, 1460, 45, 290, alpha=22)
    draw_polka_crowd(d, 930, 1210, seed=seed)
    draw_cricket_pitch(d, 1235)
    draw_dust_motes(d, t, max_alpha=95)


def draw_tattoo_art(d: ImageDraw.ImageDraw, cx: float, cy: float, sc: float, t: float):
    """Heartfelt silhouette emblem: father tossing his tiny daughter skyward."""
    glow = 0.8 + 0.2 * math.sin(t * 3.5)
    draw_glow_disc(d, cx, cy, 240 * sc, (255, 212, 112), max_alpha=int(95 * glow))
    # Outer circular ink medallion representing arm tattoo
    draw_ink_rect(d, [cx - 190 * sc, cy - 190 * sc, cx + 190 * sc, cy + 190 * sc], fill=(218, 162, 114), width=7, radius=int(190 * sc))
    draw_ink_rect(d, [cx - 166 * sc, cy - 166 * sc, cx + 166 * sc, cy + 166 * sc], fill=(246, 224, 184), width=4, radius=int(166 * sc))
    # Father silhouette standing lower left, arms raised joyfully
    fx, fy = cx - 22 * sc, cy + 118 * sc
    d.ellipse([fx - 26 * sc, fy - 152 * sc, fx + 26 * sc, fy - 102 * sc], fill=INK)
    d.polygon([(fx - 38 * sc, fy - 96 * sc), (fx + 38 * sc, fy - 96 * sc), (fx + 46 * sc, fy + 26 * sc), (fx - 46 * sc, fy + 26 * sc)], fill=INK)
    d.line([(fx - 26 * sc, fy - 86 * sc), (fx - 68 * sc, fy - 178 * sc)], fill=INK, width=int(18 * sc))
    d.line([(fx + 26 * sc, fy - 86 * sc), (fx + 62 * sc, fy - 178 * sc)], fill=INK, width=int(18 * sc))
    # Little daughter silhouette lifted playfully high in the air!
    bob = math.sin(t * 2.6) * 8 * sc
    gx, gy = cx + 4 * sc, cy - 88 * sc + bob
    d.ellipse([gx - 19 * sc, gy - 48 * sc, gx + 19 * sc, gy - 10 * sc], fill=INK)
    d.polygon([(gx - 28 * sc, gy - 8 * sc), (gx + 28 * sc, gy - 8 * sc), (gx + 42 * sc, gy + 38 * sc), (gx - 42 * sc, gy + 38 * sc)], fill=INK)
    d.line([(gx - 20 * sc, gy - 2 * sc), (gx - 68 * sc, gy - 32 * sc)], fill=INK, width=int(12 * sc))
    d.line([(gx + 20 * sc, gy - 2 * sc), (gx + 68 * sc, gy - 32 * sc)], fill=INK, width=int(12 * sc))
    # Sparkle stars around father's dream
    draw_sparkle(d, cx - 102 * sc, cy - 92 * sc, 16 * sc, col=(226, 63, 38, 220))
    draw_sparkle(d, cx + 104 * sc, cy - 110 * sc, 14 * sc, col=(243, 211, 32, 235))


def render_stage(shot: int, t: float, dur: float, heads: dict[str, Image.Image]) -> Image.Image:
    p = min(1.0, max(0.0, t / max(0.05, dur)))
    canvas = Image.new("RGB", (W, H), (240, 235, 225))

    # ---- ACT 1 (S01..S06): Quirky Hook -> Contradiction -> Setup -> Prophecy -> Crossroads ----
    if shot == 1:
        draw_himachal_bg(canvas, (112, 186, 234), (244, 234, 188), t=t)
        d = ImageDraw.Draw(canvas, "RGBA")
        # Animated curving swing path of cloth ball!
        bx = 640 + p * 270
        by = 980 - math.sin(p * math.pi) * 230 + p * 120
        for k in range(6):
            u = max(0.0, p - k * 0.06)
            tx = 640 + u * 270
            ty = 980 - math.sin(u * math.pi) * 230 + u * 120
            d.ellipse([tx - 10, ty - 10, tx + 10, ty + 10], fill=(246, 206, 62, max(20, 170 - k * 28)))
        draw_puppet(canvas, heads, x=430, foot_y=1635, scale=1.10, outfit="rn_child", head_key="child_smile", l_arm=(145, -45), r_arm=(-55 + p * 40, -15), t=t)
        draw_cloth_ball(d, bx, by, r=36)
        draw_dust_motes(d, t, max_alpha=85)

    elif shot == 2:
        draw_himachal_bg(canvas, (94, 176, 232), (222, 240, 250), houses=True, t=t)
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_puppet(canvas, heads, x=540, foot_y=1645, scale=0.92, outfit="rn_child", head_key="child_smile", l_arm=(110, 12), r_arm=(70, -12), t=t)
        draw_cloth_ball(d, 648, 1345, r=24)

    elif shot == 3:
        draw_himachal_bg(canvas, (152, 204, 234), (246, 224, 162), houses=False, t=t)
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_wooden_stumps(d, 870, 1525, h=190)
        draw_puppet(canvas, heads, x=260, foot_y=1635, scale=0.94, outfit="rn_child", head_key="child_smile", l_arm=(110, 12), r_arm=(-32 + p * 30, -10), t=t)
        draw_puppet(canvas, heads, x=680, foot_y=1635, scale=0.98, outfit="rn_bro", head_key="bro_smile", l_arm=(108, 12), r_arm=(58, 52), r_prop="bat", r_prop_ang=12, t=t)
        draw_cloth_ball(d, 385 + p * 230, 1180 + math.sin(p * math.pi) * -90, r=24)

    elif shot == 4:
        canvas.paste(make_gradient((238, 206, 118), (250, 234, 178)), (0, 0))
        d = ImageDraw.Draw(canvas, "RGBA")
        d.rectangle([0, 1290, W, H], fill=(198, 168, 122), outline=INK, width=4)
        draw_glow_disc(d, 540, 880, 340, (255, 240, 162), max_alpha=80)
        draw_puppet(canvas, heads, x=355, foot_y=1650, scale=1.08, outfit="rn_dad", head_key="dad_warm", l_arm=(108, 12), r_arm=(58, 16), t=t)
        draw_puppet(canvas, heads, x=720, foot_y=1650, scale=0.92, outfit="rn_bro", head_key="bro_smile", l_arm=(110, 12), r_arm=(48, -32), r_prop="bat", r_prop_ang=-10, t=t)
        draw_dust_motes(d, t, max_alpha=90)

    elif shot == 5:
        canvas.paste(make_gradient((236, 198, 98), (248, 232, 164)), (0, 0))
        d = ImageDraw.Draw(canvas, "RGBA")
        d.rectangle([0, 1290, W, H], fill=(194, 164, 118), outline=INK, width=4)
        draw_puppet(canvas, heads, x=355, foot_y=1655, scale=1.08, outfit="rn_dad", head_key="dad_warm", l_arm=(108, 12), r_arm=(-32, -25), t=t)
        draw_puppet(canvas, heads, x=710, foot_y=1655, scale=0.88, outfit="rn_child", head_key="child_smile", l_arm=(110, 12), r_arm=(64, -22), t=t)
        draw_speech_bubble(d, "INDIA KHELEGI!", 635, 650, fill=(252, 250, 244), text_col=ACTIVE_RED, tail_dir="bl", font_sz=54)

    elif shot == 6:
        # SIGNATURE METAPHOR #1: Split-screen crossroads at ~11-13s!
        left = Image.new("RGB", (W, H), (220, 220, 220))
        draw_himachal_bg(left, (78, 86, 128), (154, 146, 168), night=True, houses=True, t=t)
        draw_puppet(left, heads, x=265, foot_y=1610, scale=0.86, outfit="rn_child", head_key="child_smile", l_arm=(108, 12), r_arm=(72, -12), t=t)

        right = Image.new("RGB", (W, H), (220, 220, 220))
        draw_stadium_bg(right, (68, 152, 228), (192, 232, 250), lights=True, seed=6, t=t)
        draw_puppet(right, heads, x=815, foot_y=1610, scale=0.88, outfit="rn_india_plain", head_key="hero_smile", l_arm=(108, 12), r_arm=(72, -12), t=t)

        canvas = draw_split_crossroads(left, right, t, left_label="GAON?", right_label="INDIA?", label_y_frac=0.305, seed=6)

    # ---- ACT 2 (S07..S17): 3 Spaced Gut-Punches + Milestones + Empty Shelf ----
    elif shot == 7:
        # GUT-PUNCH #1a: 1999 Father lost at age 3 (Mom cries; innocent little daughter stays calm)
        draw_himachal_bg(canvas, (30, 36, 72), (74, 68, 108), night=True, houses=True, t=t)
        draw_mood_vignette(canvas, strength=0.30, tint=(14, 16, 32))
        draw_puppet(canvas, heads, x=395, foot_y=1645, scale=1.06, outfit="rn_mom", head_key="mom_warm", l_arm=(108, 12), r_arm=(66, 10), crying=True, t=t)
        draw_puppet(canvas, heads, x=685, foot_y=1645, scale=0.76, outfit="rn_child", head_key="child_smile", l_arm=(108, 12), r_arm=(72, -12), crying=False, t=t)

    elif shot == 8:
        # GUT-PUNCH #1b: Mother took Class IV job alone (office file held cleanly in her left hand!)
        canvas.paste(make_gradient((64, 72, 106), (132, 128, 152)), (0, 0))
        d = ImageDraw.Draw(canvas, "RGBA")
        d.rectangle([0, 1265, W, H], fill=(102, 92, 88), outline=INK, width=4)
        draw_spotlight_cone(d, 540, 180, 540, 1340, 58, 360, rgb=(255, 228, 174), alpha=26)
        # Draw file folder right at Mom's left hand coordinate (computed from scale=1.10, l_arm=(106, 10))
        mx, m_foot, m_sc = 415, 1650, 1.10
        m_sh_y = (m_foot - 340 * m_sc) - 252 * m_sc
        m_sx = mx - 104 * m_sc * 0.88
        m_sy = m_sh_y + 24 * m_sc
        m_ex = m_sx + math.cos(math.radians(106)) * 124 * m_sc
        m_ey = m_sy + math.sin(math.radians(106)) * 124 * m_sc
        m_hx = m_ex + math.cos(math.radians(116)) * 116 * m_sc
        m_hy = m_ey + math.sin(math.radians(116)) * 116 * m_sc
        draw_ink_rect(d, [m_hx - 58, m_hy - 12, m_hx + 58, m_hy + 116], fill=(224, 184, 112), width=5, radius=8)
        draw_ink_rect(d, [m_hx - 40, m_hy + 10, m_hx + 40, m_hy + 28], fill=(248, 244, 232), width=2, radius=3)
        draw_puppet(canvas, heads, x=mx, foot_y=m_foot, scale=m_sc, outfit="rn_mom", head_key="mom_warm", l_arm=(106, 10), r_arm=(70, -10), t=t)
        draw_puppet(canvas, heads, x=705, foot_y=1650, scale=0.82, outfit="rn_child", head_key="child_smile", l_arm=(110, 12), r_arm=(70, -12), t=t)

    elif shot == 9:
        # GUT-PUNCH #2a: Father's tattoo on her arm!
        canvas.paste(make_gradient((38, 42, 74), (104, 88, 126)), (0, 0))
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_tattoo_art(d, W / 2, 980, sc=1.15, t=t)
        draw_dust_motes(d, t, col=(255, 232, 168), max_alpha=110)
        draw_mood_vignette(canvas, strength=0.28, tint=(18, 16, 34))

    elif shot == 10:
        # SIGNATURE METAPHOR #2: Memorial stumps + cloth ball + flickering diya in rain!
        canvas = draw_memorial_diya_rain(canvas, t, object_type="none", seed=10)
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_cloth_ball(d, 365, 1362, r=38)

    elif shot == 11:
        # Hope restarts — Uncle PE teacher -> Dharamshala HPCA Academy!
        draw_himachal_bg(canvas, (94, 182, 236), (222, 242, 248), houses=False, t=t)
        d = ImageDraw.Draw(canvas, "RGBA")
        # Crisp academy net frame
        draw_ink_rect(d, [70, 880, 390, 1280], fill=(214, 224, 222, 95), width=4)
        for nx in range(110, 390, 42):
            d.line([(nx, 880), (nx, 1280)], fill=(96, 108, 114, 130), width=2)
        draw_puppet(canvas, heads, x=365, foot_y=1650, scale=1.08, outfit="rn_uncle", head_key="uncle_warm", l_arm=(108, 12), r_arm=(64, -12), t=t)
        draw_puppet(canvas, heads, x=700, foot_y=1650, scale=1.10, outfit="rn_academy", head_key="hero_smile", l_arm=(108, 12), r_arm=(60, -18), t=t)
        draw_red_ball(d, 855, 1125, r=24)

    elif shot == 12:
        # 2022 Birmingham — Australia stands tall!
        draw_stadium_bg(canvas, (30, 46, 102), (88, 102, 164), lights=True, seed=12, t=t)
        for ax, sc_a in ((245, 0.94), (540, 1.04), (835, 0.94)):
            draw_puppet(canvas, heads, x=ax, foot_y=1625, scale=sc_a, outfit="rn_aus", head_key="aus_stern", l_arm=(140, 62), r_arm=(40, -62), t=t)

    elif shot == 13:
        # 4/18! Shattered stumps + swinging red ball + popping stat card!
        draw_stadium_bg(canvas, (112, 46, 128), (232, 146, 68), (186, 86, 134), lights=True, seed=13, t=t)
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_wooden_stumps(d, 745, 1575, h=240, scatter=min(1.0, p * 1.4))
        draw_puppet(canvas, heads, x=325, foot_y=1655, scale=1.16, outfit="rn_india_plain", head_key="hero_joy", l_arm=(138, -72), r_arm=(-35, -35), t=t)
        draw_red_ball(d, 560 + p * 190, 1160 + p * 145, r=26)
        sc_pop = ease_out_back(min(1.0, t / 0.25))
        bw, bh = int(310 * sc_pop), int(146 * sc_pop)
        bx, by = 710 - bw / 2, 735 - bh / 2
        draw_ink_rect(d, [bx, by, bx + bw, by + bh], fill=YELLOW_STRIP, width=6, radius=16)
        if sc_pop > 0.5:
            d.text((710, 738), "4 / 18", font=get_font(int(108 * sc_pop)), fill=ACTIVE_RED, anchor="mm")
        draw_confetti(d, t)

    elif shot == 14:
        # ICC Emerging Cricketer 2022 Award
        draw_stadium_bg(canvas, (38, 56, 136), (112, 148, 224), lights=True, seed=14, t=t)
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_glow_disc(d, 540, 880, 420, (255, 228, 108), max_alpha=92)
        draw_puppet(canvas, heads, x=540, foot_y=1655, scale=1.18, outfit="rn_india_plain", head_key="hero_joy", l_arm=(132, -88), r_arm=(48, 88), t=t)
        draw_ink_rect(d, [440, 1110, 640, 1290], fill=(248, 206, 52), width=5, radius=18)
        d.text((540, 1165), "ICC", font=get_font(54), fill=INK, anchor="mm")
        d.text((540, 1232), "2022", font=get_font(62), fill=ACTIVE_RED, anchor="mm")
        draw_confetti(d, t)

    elif shot == 15:
        # GUT-PUNCH #3a: 2025 stress fracture setback
        canvas.paste(make_gradient((58, 70, 96), (114, 124, 148)), (0, 0))
        d = ImageDraw.Draw(canvas, "RGBA")
        d.rectangle([0, 1340, W, H], fill=(74, 80, 96), outline=INK, width=4)
        # Pulsing crimson injury halo around lower back
        pulse = 0.72 + 0.28 * math.sin(t * 7.5)
        draw_glow_disc(d, 540, 1180, 210 * pulse, (226, 63, 38), max_alpha=110)
        draw_puppet(canvas, heads, x=540, foot_y=1655, scale=1.14, outfit="rn_rehab", head_key="hero_sad", l_arm=(118, 42), r_arm=(62, -42), t=t)
        draw_mood_vignette(canvas, strength=0.32, tint=(20, 22, 36))

    elif shot == 16:
        # GUT-PUNCH #3b: 9 months sidelined, rain + tears
        canvas.paste(make_gradient((42, 48, 78), (82, 92, 124)), (0, 0))
        d = ImageDraw.Draw(canvas, "RGBA")
        # Sidelined clock badge
        cx, cy = 800, 745
        d.ellipse([cx - 102, cy - 102, cx + 102, cy + 102], fill=(248, 244, 232), outline=INK, width=6)
        d.text((cx, cy - 18), "9", font=get_font(92), fill=ACTIVE_RED, anchor="mm")
        d.text((cx, cy + 44), "MO", font=get_font(44), fill=INK, anchor="mm")
        d.rectangle([0, 1365, W, H], fill=(56, 54, 68), outline=INK, width=4)
        draw_puppet(canvas, heads, x=465, foot_y=1655, scale=1.14, outfit="rn_rehab", head_key="hero_cry", crying=True, l_arm=(108, 12), r_arm=(72, -12), t=t)
        draw_rain_overlay(d, t, count=52, seed=16)
        draw_mood_vignette(canvas, strength=0.32, tint=(14, 18, 34))

    elif shot == 17:
        # SIGNATURE METAPHOR #3: False tragic ending — Empty trophy shelf with dashed '?'!
        canvas = draw_empty_trophy_shelf(canvas, t, past_years=("2022", "2025"))

    # ---- ACT 3 (S18..S22): Miracle Twist -> Final -> Maiden WC -> Reveal (~86-88%) -> Callback ----
    elif shot == 18:
        # MIRACLE TWIST (`twist_s` — BGM swells huge!): Warm mentor believes in her comeback!
        canvas.paste(blend_night_to_sunrise(0.45 + 0.35 * p), (0, 0))
        d = ImageDraw.Draw(canvas, "RGBA")
        d.rectangle([0, 1300, W, H], fill=(82, 138, 86), outline=INK, width=4)
        draw_glow_disc(d, 540, 880, 400, (255, 224, 118), max_alpha=75)
        draw_puppet(canvas, heads, x=340, foot_y=1655, scale=1.10, outfit="rn_coach", head_key="uncle_warm", l_arm=(108, 12), r_arm=(58, -18), t=t)
        draw_puppet(canvas, heads, x=725, foot_y=1655, scale=1.12, outfit="rn_india_plain", head_key="hero_smile", l_arm=(110, 12), r_arm=(68, -16), t=t)
        draw_speech_bubble(d, "TU READY HAI!", 520, 625, fill=(252, 250, 244), text_col=INK, tail_dir="bl", font_sz=52)

    elif shot == 19:
        # Nov 2, 2025 Final — 8 overs, just 28 runs chokehold!
        draw_stadium_bg(canvas, (132, 68, 146), (232, 142, 74), (192, 92, 142), lights=True, seed=19, t=t)
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_puppet(canvas, heads, x=415, foot_y=1655, scale=1.18, outfit="rn_india_plain", head_key="hero_smile", l_arm=(145, -75), r_arm=(-48, -32), t=t)
        draw_red_ball(d, 635 + p * 165, 980 + p * 185, r=26)
        draw_ink_rect(d, [615, 650, 960, 815], fill=YELLOW_STRIP, width=6, radius=16)
        d.text((787, 735), "8 - 0 - 28", font=get_font(78), fill=INK, anchor="mm")
        draw_dust_motes(d, t, max_alpha=115)

    elif shot == 20:
        # India wins maiden Women's ODI World Cup! (distinct teammate silhouettes/scales)
        draw_stadium_bg(canvas, (26, 44, 108), (82, 96, 158), lights=True, seed=20, t=t)
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_firework(d, 220, 560, t, 0.15, (255, 224, 96))
        draw_firework(d, 860, 540, t, 0.65, (132, 224, 255))
        draw_puppet(canvas, heads, x=230, foot_y=1625, scale=0.92, outfit="rn_india_plain", head_key="mate_smile", l_arm=(112, -55), r_arm=(58, 12), t=t)
        draw_puppet(canvas, heads, x=540, foot_y=1650, scale=1.14, outfit="rn_india_plain", head_key="hero_joy", l_arm=(132, -88), r_arm=(48, 88), t=t)
        draw_puppet(canvas, heads, x=855, foot_y=1628, scale=0.98, outfit="rn_india_plain", head_key="mate_pony", l_arm=(124, 12), r_arm=(64, -55), t=t)
        draw_confetti(d, t)

    elif shot == 21:
        # SIGNATURE METAPHOR #4: DELAYED REVEAL (~85-88%) — FIRST #10 & FULL NAME!
        canvas = draw_marquee_reveal_arch(
            canvas, heads, "RENUKA SINGH THAKUR", t,
            outfit="rn_india_10", head_key="hero_joy", prop="", gloves=False, stars=STARS,
        )
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_confetti(d, t)

    elif shot == 22:
        # POETIC CLOSING CALLBACK — Night -> Golden Sunrise + World Cup + Cloth Ball + Father Tattoo Halo!
        k = min(1.0, max(0.0, (p - 0.04) / 0.70))
        canvas.paste(blend_night_to_sunrise(k), (0, 0))
        d = ImageDraw.Draw(canvas, "RGBA")
        if k < 0.50:
            draw_stars(d, t, alpha=int(190 * (1.0 - k / 0.50)))
        sun_y = 1120 - k * 340
        draw_glow_disc(d, 540, sun_y, 410, (255, 224, 98), max_alpha=int(75 + 115 * k))
        d.ellipse([340, sun_y - 200, 740, sun_y + 200], fill=(255, 240, 128, int(95 + 150 * k)))
        # Subtle glowing father-tossing-daughter dream floating in golden morning sky
        draw_tattoo_art(d, 540, 560, sc=0.58, t=t)
        draw_cricket_pitch(d, 1265)
        draw_puppet(canvas, heads, x=540, foot_y=1670, scale=1.18, outfit="rn_india_10", head_key="hero_joy", l_arm=(108, 12), r_arm=(48, -62), t=t)
        # Golden World Cup trophy cleanly to the right (ZERO overlap with jersey #10!) + cloth ball left
        tx, ty, sc_t = 768, 1180, 0.90
        tc = (248, 206, 52)
        draw_glow_disc(d, tx, ty - 30, 155, (255, 228, 104), max_alpha=76)
        d.rounded_rectangle([tx - 56 * sc_t, ty + 28 * sc_t, tx + 56 * sc_t, ty + 56 * sc_t], radius=6, fill=(78, 56, 36), outline=INK, width=4)
        d.polygon([(tx - 24 * sc_t, ty + 28 * sc_t), (tx + 24 * sc_t, ty + 28 * sc_t), (tx + 12 * sc_t, ty - 22 * sc_t), (tx - 12 * sc_t, ty - 22 * sc_t)], fill=tc, outline=INK, width=4)
        d.pieslice([tx - 62 * sc_t, ty - 124 * sc_t, tx + 62 * sc_t, ty + 4 * sc_t], start=0, end=180, fill=tc, outline=INK, width=4)
        d.arc([tx - 88 * sc_t, ty - 98 * sc_t, tx - 32 * sc_t, ty - 28 * sc_t], start=90, end=270, fill=tc, width=10)
        d.arc([tx + 32 * sc_t, ty - 98 * sc_t, tx + 88 * sc_t, ty - 28 * sc_t], start=270, end=90, fill=tc, width=10)
        draw_cloth_ball(d, 300, 1290, r=42)
        draw_dust_motes(d, t, col=(255, 248, 196), max_alpha=int(75 + 95 * k), speed_mul=0.8)

    return canvas


def render_frame_full(sc: dict, t: float, heads: dict[str, Image.Image]) -> Image.Image:
    fr = render_stage(sc["shot"], t, sc["dur"], heads)
    fr = apply_cinema_drift(fr, t, sc["dur"], mode=DRIFT_MODE.get(sc["shot"], "push"), focus_y=0.45)
    fr = apply_paper_emboss(fr)
    # ZERO top banner on S21 reveal nameplate & S22 quiet sunrise closure!
    sc_ov = dict(sc, top_strip="", top_strip_2="") if sc["shot"] in (21, 22) else sc
    fr = apply_overlays(fr, sc_ov, t, sc["dur"])
    return fr


def render_scene_worker(task: dict) -> str:
    idx, sc, prev_sc = task["idx"], task["sc"], task["prev_sc"]
    n_frames, prev_n = task["n_frames"], task["prev_n"]
    heads = load_renuka_heads()
    prev_last = render_frame_full(prev_sc, (prev_n - 1) / FPS, heads) if (idx > 0 and prev_sc is not None) else None
    out_clip = CLIPS_DIR / f"seg_{idx:02d}.mp4"
    ff = subprocess.Popen(
        [
            "ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
            "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-vf", "cas=0.28",
            "-c:v", "libx264", "-preset", "medium", "-crf", "16",
            "-maxrate", "8500k", "-bufsize", "17000k",
            "-pix_fmt", "yuv420p", "-profile:v", "high", "-level", "4.1", str(out_clip),
        ],
        stdin=subprocess.PIPE,
    )
    wipe_dir = sc.get("wipe_in", "h_rl")
    for f in range(n_frames):
        fr = render_frame_full(sc, f / FPS, heads)
        if idx > 0 and f < TR_FRAMES and prev_last is not None:
            fr = xerox_torn_wipe(prev_last, fr, (f + 1) / (TR_FRAMES + 1), wipe_dir, seed=idx)
        ff.stdin.write(fr.tobytes())
    ff.stdin.close()
    if ff.wait() != 0:
        raise RuntimeError(f"ffmpeg failed on shot {idx + 1}")
    return str(out_clip)


def make_contact_sheet(frames: list[tuple[str, Image.Image]], out_path: Path, cols: int = 4):
    tw, th = 360, 640
    rows = math.ceil(len(frames) / cols)
    sheet = Image.new("RGB", (cols * tw, rows * (th + 34)), (18, 18, 22))
    d = ImageDraw.Draw(sheet)
    fn = get_font(26)
    for i, (lbl, im) in enumerate(frames):
        r, c = divmod(i, cols)
        x, y = c * tw, r * (th + 34)
        sheet.paste(im.resize((tw, th), Image.LANCZOS), (x, y + 34))
        d.text((x + 10, y + 4), lbl, font=fn, fill=(246, 198, 60))
    sheet.save(out_path, optimize=True)


def main() -> int:
    t0 = time.time()
    CLIPS_DIR.mkdir(parents=True, exist_ok=True)
    tl = json.loads((WORK_DIR / "timeline.json").read_text(encoding="utf-8"))
    scenes = tl["scenes"]
    if CUT_HEADS.exists():
        for f in CUT_HEADS.glob("*.png"):
            f.unlink()
    heads = load_renuka_heads()
    print(f"[HEADS] Extracted {len(heads)} sprites: {sorted(heads.keys())}", flush=True)

    cum_t, prev_f = 0.0, 0
    frame_counts, start_frames = [], []
    for sc in scenes:
        start_frames.append(prev_f)
        cum_t += sc["dur"]
        cur_f = int(round(cum_t * FPS))
        frame_counts.append(max(1, cur_f - prev_f))
        prev_f = cur_f

    tasks = [
        {"idx": i, "sc": sc, "prev_sc": scenes[i - 1] if i > 0 else None, "n_frames": frame_counts[i], "prev_n": frame_counts[i - 1] if i > 0 else 0}
        for i, sc in enumerate(scenes)
    ]
    workers = min(8, os.cpu_count() or 4)
    print(f"[RENDER] Rendering {len(scenes)} Renuka scenes ({sum(frame_counts)} frames, {sum(frame_counts)/FPS:.2f}s) on {workers} cores...", flush=True)
    with ProcessPoolExecutor(max_workers=workers) as ex:
        seg_files = list(ex.map(render_scene_worker, tasks))

    concat_txt = CLIPS_DIR / "concat.txt"
    concat_txt.write_text("\n".join(f"file '{sf}'" for sf in seg_files) + "\n", encoding="utf-8")

    total_dur = sum(frame_counts) / float(FPS)
    wipe_times = [sf / float(FPS) for sf in start_frames[1:]]
    # Dynamic 3-Act emotional audio arc: sad dips on loss/mom (S07-S10) & injury/shelf (S15-S17);
    # huge warm swell on miracle twist (S18)!
    sad_windows = [
        (start_frames[6] / float(FPS), (start_frames[9] + frame_counts[9]) / float(FPS)),
        (start_frames[14] / float(FPS), (start_frames[16] + frame_counts[16]) / float(FPS)),
    ]
    pivot_s = start_frames[10] / float(FPS)
    twist_s = start_frames[17] / float(FPS)
    reveal_s = start_frames[20] / float(FPS)
    sfx_events = {
        "heartbeat": [start_frames[15] / float(FPS) + 0.15, start_frames[16] / float(FPS) + 0.15],
        "bat_crack": [start_frames[12] / float(FPS) + 0.45],
        "reveal_chime": [reveal_s + 0.08],
    }

    master_wav = WORK_DIR / "voice_with_bgm_master.wav"
    print(f"[AUDIO] Mixing BGM (sad={sad_windows}, twist={twist_s:.2f}s, reveal={reveal_s:.2f}s) -> -14.1 LUFS / LRA 3.4...", flush=True)
    mix_xerox_audio(
        WORK_DIR / "voice_track.wav",
        total_dur,
        master_wav,
        wipe_times=wipe_times,
        pivot_s=pivot_s,
        twist_s=twist_s,
        reveal_s=reveal_s,
        sad_windows=sad_windows,
        sfx_events=sfx_events,
        target_lra=3.4,
    )
    da_raw = measure_audio_dead_air(WORK_DIR / "voice_track.wav")
    da_mix = measure_audio_dead_air(master_wav)
    print(f"[QA AUDIO] dead_air raw={da_raw['dead_air_pct']}% -> mixed={da_mix['dead_air_pct']}% ({da_mix['dead_air_s']}s)", flush=True)

    subprocess.run(
        [
            "ffmpeg", "-y", "-loglevel", "error",
            "-f", "concat", "-safe", "0", "-i", str(concat_txt),
            "-i", str(master_wav),
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
            "-movflags", "+faststart", "-shortest", str(OUT_MP4),
        ],
        check=True,
    )

    # Generate visual contact sheets (S01..S12, S13..S22)
    frames_1, frames_2 = [], []
    for i, sc in enumerate(scenes):
        im = render_frame_full(sc, sc["dur"] * 0.52, heads)
        lbl = f"S{sc['shot']:02d} ({sc['dur']:.1f}s) {sc.get('top_strip', '')}"
        (frames_1 if i < 12 else frames_2).append((lbl, im))
    make_contact_sheet(frames_1, WORK_DIR / "our_contact_sheet_1.png", cols=4)
    make_contact_sheet(frames_2, WORK_DIR / "our_contact_sheet_2.png", cols=4)

    mb = OUT_MP4.stat().st_size / (1024 * 1024)
    print(f"\n[DONE] {OUT_MP4} ({total_dur:.2f}s, {mb:.1f} MB) in {time.time() - t0:.1f}s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
