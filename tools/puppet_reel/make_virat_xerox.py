"""Render the 24-shot 1:1 @shreyesbagall Xerox-copy Virat Kohli Reel (`make_virat_xerox.py`).

Uses our upgraded v3 Xerox engine:
  - Natural human proportions, curved shaded torsos/limbs, chunky edge-to-edge yellow banners
  - Heavy tactile cold-pressed cotton paper tooth + warm analog wash
  - Living breathing/head-bob, smooth cinema drift, spring-overshoot pops, red active-word lift
  - Exclusive 12-frame jagged white fibrous torn-paper wipes (`h_rl` & `v_bt`)
  - Karplus-Strong acoustic guitar ballad BGM + story SFX (`heartbeat`, `bat_crack`, `reveal_chime`), -14.1 LUFS
  - STRICT no-spoiler discipline: white Delhi Test shirt (NO #18!) until S21 golden marquee arch reveal!

Outputs:
  - tools/puppet_reel/out/virat_xerox/Virat_Kohli_Xerox.mp4
  - tools/puppet_reel/out/virat_xerox/our_contact_sheet_1.png
  - tools/puppet_reel/out/virat_xerox/our_contact_sheet_2.png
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
    draw_cricket_pitch,
    draw_dust_motes,
    draw_floodlight,
    draw_glow_disc,
    draw_ink_rect,
    draw_mood_vignette,
    draw_paper_cloud,
    draw_polka_crowd,
    draw_puppet,
    draw_sparkle,
    draw_spotlight_cone,
    ease_out_back,
    get_font,
    make_gradient,
    mix_xerox_audio,
    paste_rotated,
    slice_2x2_heads,
    xerox_torn_wipe,
)

# Register Virat-specific outfits (ZERO #18 before S21!)
xe.OUTFITS.update({
    "vk_india_18":   {"top": INDIA_BLUE, "accent": INDIA_ORANGE, "pants": INDIA_BLUE, "num": "18", "pads": True},
    "vk_india_top":  {"top": INDIA_BLUE, "accent": INDIA_ORANGE, "pants": INDIA_BLUE, "num": "18", "pads": False},
    "vk_white_pads": {"top": (246, 244, 238), "accent": (58, 92, 162), "pants": (244, 242, 236), "num": "", "pads": True},
    "vk_white":      {"top": (246, 244, 238), "accent": (58, 92, 162), "pants": (244, 242, 236), "num": "", "pads": False},
    "vk_home_grey":  {"top": (122, 132, 152), "accent": (88, 96, 114), "pants": (58, 66, 86), "num": "", "pads": False},
    "vk_kid":        {"top": (248, 246, 240), "accent": (62, 128, 208), "pants": (62, 92, 148), "num": "", "pads": False},
    "prem_shirt":    {"top": (212, 224, 232), "accent": (148, 166, 182), "pants": (74, 78, 92), "num": "", "pads": False},
    "karnataka":     {"top": (222, 68, 56), "accent": (246, 206, 56), "pants": (242, 240, 234), "num": "", "pads": False},
    "coach_track":   {"top": (54, 116, 108), "accent": (244, 240, 230), "pants": (68, 74, 88), "num": "", "pads": False},
})

WORK_DIR = HERE / "out" / "virat_xerox"
RAW_HEADS = WORK_DIR / "heads_raw"
CUT_HEADS = WORK_DIR / "heads_cut"
CLIPS_DIR = WORK_DIR / "clips"
OUT_MP4 = WORK_DIR / "Virat_Kohli_Xerox.mp4"

DRIFT_MODE = {
    1: "push_deep", 2: "push", 3: "push", 4: "pull",
    5: "push", 6: "push", 7: "push_deep", 8: "push",
    9: "push", 10: "push_deep", 11: "push", 12: "pull",
    13: "pull", 14: "push_deep", 15: "push", 16: "push",
    17: "push_deep", 18: "push", 19: "pull", 20: "push",
    21: "pull", 22: "push", 23: "pull", 24: "pull",
}

_RND = random.Random(18)
CONF_COLS = [(248, 212, 54), (242, 92, 68), (53, 108, 249), (248, 246, 242), (76, 198, 128), (192, 118, 232)]
CONFETTI = [(_RND.uniform(20, W - 20), _RND.uniform(-300, H), _RND.uniform(190, 380), _RND.uniform(12, 22), _RND.choice(CONF_COLS), _RND.uniform(0, 6.28)) for _ in range(44)]
STARS = [(_RND.uniform(30, W - 30), _RND.uniform(40, 820), _RND.uniform(2, 5)) for _ in range(44)]


def load_virat_heads() -> dict[str, Image.Image]:
    CUT_HEADS.mkdir(parents=True, exist_ok=True)
    bank: dict[str, Image.Image] = {}
    j_cut = HERE / "out" / "jemimah_xerox" / "heads_cut"
    sheets = [
        (RAW_HEADS / "hero_adult_2x2.png", ("hero_smile", "hero_sad", "hero_cry", "hero_grit")),
        (RAW_HEADS / "kid_rival_2x2.png", ("kid_smile", "kid_proud", "rival_bowl", "rival_shock")),
        (RAW_HEADS / "family_2x2.png", ("kid_smile", "dad_prem", "coach_raj", "rival_bowl")),
    ]
    for path, keys in sheets:
        if all((CUT_HEADS / f"{k}.png").exists() for k in keys):
            for k in keys:
                bank[k] = Image.open(CUT_HEADS / f"{k}.png").convert("RGBA")
        elif path.exists():
            cut = slice_2x2_heads(path, keys, target_h=360)
            for k, im in cut.items():
                im.save(CUT_HEADS / f"{k}.png")
                bank[k] = im
    # Reuse already-cut editorial Indian dad/coach sprites & polished boy/rival fallbacks if family_2x2 is missing
    if "dad_prem" not in bank and (j_cut / "dad_young.png").exists():
        bank["dad_prem"] = Image.open(j_cut / "dad_young.png").convert("RGBA")
    if "coach_raj" not in bank and (j_cut / "coach.png").exists():
        bank["coach_raj"] = Image.open(j_cut / "coach.png").convert("RGBA")
    if "kid_smile" not in bank:
        bank["kid_smile"] = xe.make_procedural_head("bro_smile")
    if "rival_bowl" not in bank:
        bank["rival_bowl"] = xe.make_procedural_head("bro_stern")
    return bank


def draw_stars(d: ImageDraw.ImageDraw, t: float, alpha: int = 210):
    for i, (sx, sy, sr) in enumerate(STARS):
        tw = 0.65 + 0.35 * math.sin(t * 2.8 + i * 1.1)
        r = max(1.5, sr * tw)
        d.ellipse([sx - r, sy - r, sx + r, sy + r], fill=(255, 250, 224, alpha))


def draw_confetti(d: ImageDraw.ImageDraw, t: float):
    for x, y0, spd, sz, col, ph in CONFETTI:
        yy = (y0 + t * spd) % (H + 260) - 120
        xx = x + math.sin(t * 2.4 + ph) * 28
        ang = t * 2.2 + ph
        dx, dy = math.cos(ang) * sz, math.sin(ang) * sz * 0.55
        pts = [(xx - dx, yy - dy), (xx + dy, yy - dx * 0.4), (xx + dx, yy + dy), (xx - dy, yy + dx * 0.4)]
        d.polygon(pts, fill=col, outline=INK, width=1)


def draw_firework(d: ImageDraw.ImageDraw, cx: float, cy: float, t: float, phase: float, col=(255, 226, 98)):
    u = ((t * 0.85 + phase) % 1.0)
    rad = 28 + u * 165
    fade = max(0.0, 1.0 - max(0.0, u - 0.55) / 0.45)
    if fade <= 0.05:
        return
    c_rgba = col + (int(255 * fade),)
    for k in range(14):
        a = k * (2 * math.pi / 14)
        x0, y0 = cx + math.cos(a) * rad * 0.45, cy + math.sin(a) * rad * 0.45
        x1, y1 = cx + math.cos(a) * rad, cy + math.sin(a) * rad
        d.line([(x0, y0), (x1, y1)], fill=c_rgba, width=5)
        d.ellipse([x1 - 5, y1 - 5, x1 + 5, y1 + 5], fill=(255, 252, 240, int(255 * fade)))


def draw_stadium(canvas: Image.Image, top_rgb, bot_rgb, mid_rgb=None, *, lights=True, crowd=True, moon=False, seed=18):
    canvas.paste(make_gradient(top_rgb, bot_rgb, mid_rgb, 0.45), (0, 0))
    d = ImageDraw.Draw(canvas, "RGBA")
    if moon:
        draw_glow_disc(d, 220, 480, 175, (255, 248, 210), max_alpha=78)
        d.ellipse([160, 420, 280, 540], fill=(255, 252, 224))
    if lights:
        draw_spotlight_cone(d, 108, 468, 480, 1380, 44, 290, (255, 248, 206), alpha=24)
        draw_spotlight_cone(d, 972, 468, 600, 1380, 44, 290, (255, 248, 206), alpha=24)
        draw_floodlight(d, 108, 430, 960)
        draw_floodlight(d, 972, 430, 960)
    if crowd:
        draw_polka_crowd(d, 870, 1180, seed=seed)
    draw_cricket_pitch(d, 1210)
    return d


def draw_vintage_scooter(d: ImageDraw.ImageDraw, cx: float, cy: float, sc: float = 1.0):
    """Iconic vintage Indian cream/teal scooter carrying front cricket kit bag!"""
    body = (76, 158, 146)
    cream = (246, 240, 222)
    # Wheels
    for wx in (cx - 170 * sc, cx + 175 * sc):
        d.ellipse([wx - 58 * sc, cy + 48 * sc, wx + 58 * sc, cy + 164 * sc], fill=(42, 42, 48), outline=INK, width=5)
        d.ellipse([wx - 28 * sc, cy + 78 * sc, wx + 28 * sc, cy + 134 * sc], fill=cream, outline=INK, width=3)
    # Body rear fender + footboard + front shield
    d.polygon([
        (cx - 210 * sc, cy + 46 * sc), (cx - 72 * sc, cy + 12 * sc),
        (cx + 120 * sc, cy + 80 * sc), (cx + 148 * sc, cy - 82 * sc),
        (cx + 194 * sc, cy - 82 * sc), (cx + 218 * sc, cy + 92 * sc),
        (cx + 96 * sc, cy + 118 * sc), (cx - 188 * sc, cy + 106 * sc),
    ], fill=body, outline=INK, width=5)
    # Cream seats
    draw_ink_rect(d, [cx - 190 * sc, cy - 16 * sc, cx - 22 * sc, cy + 18 * sc], fill=(64, 48, 38), width=4, radius=10)
    # Handlebar + headlight
    d.line([(cx + 164 * sc, cy - 82 * sc), (cx + 146 * sc, cy - 150 * sc)], fill=INK, width=10)
    d.ellipse([cx + 150 * sc, cy - 172 * sc, cx + 214 * sc, cy - 116 * sc], fill=(255, 246, 198), outline=INK, width=4)
    # Red cricket kit bag resting on front footboard!
    draw_ink_rect(d, [cx + 38 * sc, cy - 8 * sc, cx + 134 * sc, cy + 82 * sc], fill=(218, 66, 56), width=4, radius=14)
    d.polygon([(cx + 96 * sc, cy - 6 * sc), (cx + 114 * sc, cy - 10 * sc), (cx + 132 * sc, cy - 116 * sc), (cx + 112 * sc, cy - 114 * sc)], fill=(218, 184, 114), outline=INK, width=3)


def draw_dressing_room(canvas: Image.Image):
    canvas.paste(make_gradient((38, 68, 122), (62, 102, 162)), (0, 0))
    d = ImageDraw.Draw(canvas, "RGBA")
    lw = W // 5
    for k in range(6):
        lx = k * lw
        d.rectangle([lx, 410, lx + lw, 1460], fill=(56, 98, 158) if k % 2 == 0 else (46, 86, 146), outline=INK, width=4)
        for vy in (475, 500, 525):
            d.line([(lx + 36, vy), (lx + lw - 36, vy)], fill=(26, 52, 98), width=6)
        d.ellipse([lx + lw - 36, 912, lx + lw - 16, 938], fill=(246, 208, 68), outline=INK, width=3)
    d.rectangle([0, 1460, W, H], fill=(72, 78, 98), outline=INK, width=4)
    d.rectangle([0, 1348, W, 1416], fill=(168, 114, 62), outline=INK, width=4)
    return d


def render_stage(shot: int, t: float, dur: float, heads: dict[str, Image.Image]) -> Image.Image:
    p = min(1.0, max(0.0, t / max(0.01, dur)))
    canvas = Image.new("RGB", (W, H), (28, 38, 72))
    d = ImageDraw.Draw(canvas, "RGBA")

    # ---- S01: 2:30 AM Wound Hook ----
    if shot == 1:
        canvas.paste(make_gradient((18, 24, 58), (44, 56, 98)), (0, 0))
        d = ImageDraw.Draw(canvas, "RGBA")
        # Night window left + moon
        draw_ink_rect(d, [80, 500, 320, 790], fill=(18, 26, 62), width=5, radius=6)
        draw_glow_disc(d, 210, 595, 110, (255, 246, 186), max_alpha=68)
        d.ellipse([180, 560, 250, 630], fill=(255, 248, 198))
        d.line([(200, 500), (200, 790)], fill=(214, 210, 202), width=6)
        d.line([(80, 645), (320, 645)], fill=(214, 210, 202), width=6)
        # Digital 2:30 AM glowing bedside clock right!
        draw_ink_rect(d, [710, 650, 995, 785], fill=(26, 26, 36), width=5, radius=14)
        draw_glow_disc(d, 852, 718, 150, (236, 68, 52), max_alpha=68)
        d.text((852, 720), "2:30 AM", font=get_font(78), fill=(252, 92, 68), anchor="mm")
        d.rectangle([0, 1460, W, H], fill=(42, 36, 48), outline=INK, width=4)
        draw_mood_vignette(canvas, strength=0.34, tint=(10, 12, 28))
        draw_puppet(canvas, heads, x=520, foot_y=1675, scale=1.22, outfit="vk_home_grey", head_key="hero_cry", crying=True, t=t, l_arm=(128, -82), r_arm=(52, 82))

    # ---- S02: 1998 West Delhi — Father Prem + 9yo Son on Scooter! ----
    elif shot == 2:
        canvas.paste(make_gradient((236, 198, 102), (250, 236, 168)), (0, 0))
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_glow_disc(d, 850, 240, 220, (255, 236, 130), max_alpha=90)
        d.ellipse([785, 175, 915, 305], fill=(255, 246, 158))
        draw_paper_cloud(d, 210 + t * 22, 330, 1.0)
        # Pastel Delhi houses
        for x0, y0, x1, y1, col in ((0, 560, 270, 1080, (236, 182, 152)), (270, 620, 560, 1080, (176, 210, 228)), (560, 540, 820, 1080, (242, 216, 152)), (820, 600, 1080, 1080, (202, 224, 188))):
            draw_ink_rect(d, [x0, y0, x1, y1], fill=col, width=4)
        d.rectangle([0, 1080, W, H], fill=(214, 198, 162), outline=INK, width=4)
        sx = 490 + p * 75
        draw_puppet(canvas, heads, x=sx - 130, foot_y=1355, scale=0.78, outfit="vk_kid", head_key="kid_smile", l_arm=(112, -16), r_arm=(32, 12), t=t)
        draw_puppet(canvas, heads, x=sx + 68, foot_y=1350, scale=0.92, outfit="prem_shirt", head_key="dad_prem", l_arm=(110, 10), r_arm=(64, 18), t=t + 0.3)
        draw_vintage_scooter(d, sx, 1205, sc=1.08)
        draw_dust_motes(d, t, col=(255, 248, 206), max_alpha=120)

    # ---- S03: Front Kit Bag + Academy Gate ----
    elif shot == 3:
        canvas.paste(make_gradient((174, 216, 236), (242, 244, 238)), (0, 0))
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_glow_disc(d, 850, 220, 185, (255, 242, 152), max_alpha=85)
        d.ellipse([790, 160, 910, 280], fill=(255, 244, 158))
        # Practice nets + ground
        d.rectangle([80, 560, 1000, 1090], outline=(84, 92, 102), width=5)
        for nx in range(130, 1000, 68):
            d.line([(nx, 560), (nx, 1090)], fill=(122, 130, 138), width=2)
        for ny in range(620, 1090, 68):
            d.line([(80, ny), (1000, ny)], fill=(122, 130, 138), width=2)
        d.rectangle([0, 1090, W, H], fill=(108, 184, 102), outline=INK, width=4)
        draw_puppet(canvas, heads, x=320, foot_y=1645, scale=0.96, outfit="vk_kid", head_key="kid_smile", l_arm=(112, -16), r_arm=(-40, -40), r_prop="bat", r_prop_ang=8, t=t)
        draw_puppet(canvas, heads, x=755, foot_y=1655, scale=1.18, outfit="prem_shirt", head_key="dad_prem", l_arm=(114, 14), r_arm=(66, -14), t=t + 0.3)
        draw_dust_motes(d, t, col=(255, 252, 224), max_alpha=95)

    # ---- S04: One Dream — Team India ----
    elif shot == 4:
        draw_stadium(canvas, (124, 186, 236), (242, 234, 194), lights=False, seed=4)
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_glow_disc(d, 540, 820, 380, (255, 232, 130), max_alpha=92)
        draw_puppet(canvas, heads, x=540, foot_y=1665, scale=1.06, outfit="vk_kid", head_key="kid_proud", l_arm=(128, -80), r_arm=(-38, -46), r_prop="bat", r_prop_ang=4, t=t)
        draw_dust_motes(d, t, col=(255, 248, 206), max_alpha=115)

    # ---- S05: Dec 2006 — Delhi vs Karnataka (446) ----
    elif shot == 5:
        draw_stadium(canvas, (158, 188, 224), (234, 226, 214), lights=False, seed=5)
        d = ImageDraw.Draw(canvas, "RGBA")
        # Retro scoreboard card right-top
        draw_ink_rect(d, [250, 495, 830, 695], fill=(24, 48, 42), width=6, radius=14)
        d.text((540, 550), "KARNATAKA — 1ST INN", font=get_font(44), fill=(246, 242, 232), anchor="mm")
        d.text((540, 634), "446", font=get_font(96), fill=ARCH_GOLD, anchor="mm")
        draw_puppet(canvas, heads, x=540, foot_y=1675, scale=1.20, outfit="vk_white_pads", head_key="hero_grit", l_arm=(132, -84), r_arm=(48, 84), r_prop="bat", r_prop_ang=12, gloves=True, t=t)

    # ---- S06: 40* Naabaad Overnight ----
    elif shot == 6:
        draw_stadium(canvas, (162, 92, 134), (244, 178, 92), (218, 128, 124), lights=True, seed=6)
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_glow_disc(d, 770, 670, 220, (255, 226, 118), max_alpha=72)
        d.text((770, 670), "40*", font=get_font(200), fill=ARCH_GOLD, anchor="mm", stroke_width=12, stroke_fill=INK)
        draw_puppet(canvas, heads, x=370, foot_y=1675, scale=1.20, outfit="vk_white_pads", head_key="hero_grit", l_arm=(124, -68), r_arm=(52, 68), r_prop="bat", r_prop_ang=10, gloves=True, t=t)

    # ---- S07: Father Passed Away — Silent Candle Vigil ----
    elif shot == 7:
        canvas.paste(make_gradient((16, 20, 44), (38, 42, 72)), (0, 0))
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_stars(d, t, alpha=160)
        d.rectangle([0, 1460, W, H], fill=(32, 28, 38), outline=INK, width=4)
        # Warm glowing memorial candle silhouette right
        draw_glow_disc(d, 760, 1180, 240, (255, 198, 96), max_alpha=82)
        draw_ink_rect(d, [732, 1220, 788, 1460], fill=(246, 236, 214), width=4, radius=6)
        d.ellipse([746, 1150, 774, 1218], fill=(255, 228, 118))
        draw_mood_vignette(canvas, strength=0.38, tint=(8, 8, 18))
        draw_puppet(canvas, heads, x=410, foot_y=1675, scale=1.20, outfit="vk_home_grey", head_key="hero_cry", crying=True, t=t, l_arm=(108, 10), r_arm=(72, -10))

    # ---- S08: Broken Home, Sitting Beside Papa ----
    elif shot == 8:
        canvas.paste(make_gradient((22, 28, 56), (52, 58, 92)), (0, 0))
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_ink_rect(d, [70, 520, 310, 790], fill=(20, 24, 52), width=5, radius=6)
        d.rectangle([0, 1460, W, H], fill=(42, 36, 48), outline=INK, width=4)
        draw_mood_vignette(canvas, strength=0.34, tint=(12, 12, 26))
        draw_puppet(canvas, heads, x=540, foot_y=1675, scale=1.22, outfit="vk_home_grey", head_key="hero_sad", crying=True, t=t, l_arm=(112, -26), r_arm=(68, 26))

    # ---- S09: World Thought He Wouldn't Play ----
    elif shot == 9:
        draw_stadium(canvas, (76, 86, 118), (146, 152, 174), lights=False, seed=9)
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_mood_vignette(canvas, strength=0.28, tint=(24, 28, 46))
        draw_puppet(canvas, heads, x=540, foot_y=1675, scale=1.20, outfit="vk_white", head_key="hero_sad", l_arm=(112, 10), r_arm=(68, -10), t=t)

    # ---- S10: Dry Eyes, Broken Heart Vortex ----
    elif shot == 10:
        canvas.paste(make_gradient((42, 32, 68), (82, 62, 124)), (0, 0))
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_stars(d, t, alpha=110)
        d.rectangle([0, 1460, W, H], fill=(34, 26, 54), outline=INK, width=4)
        pulse = 0.86 + 0.14 * math.sin(t * 10.5)
        draw_glow_disc(d, 540, 680, 420 * pulse, (158, 118, 222), max_alpha=88)
        for ring in range(7):
            r = 152 + ring * 54
            a0 = (t * 180 * (1 if ring % 2 == 0 else -1) + ring * 52) % 360
            col = (228, 212, 255, max(50, 210 - ring * 22)) if ring % 2 == 0 else (142, 104, 206, 175)
            d.arc([540 - r, 650 - r * 0.56, 540 + r, 650 + r * 0.56], start=a0, end=a0 + 250, fill=col, width=max(6, 21 - ring * 2))
        draw_mood_vignette(canvas, strength=0.34, tint=(16, 10, 28))
        draw_puppet(canvas, heads, x=540, foot_y=1675, scale=1.22, outfit="vk_home_grey", head_key="hero_sad", l_arm=(-128, 74), r_arm=(-52, -74), t=t)

    # ---- S11: Phone Call to Coach — "Main Khelunga" ----
    elif shot == 11:
        canvas.paste(make_gradient((42, 68, 102), (96, 128, 162)), (0, 0))
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_ink_rect(d, [80, 520, 320, 810], fill=(214, 178, 108), width=5, radius=6)
        d.line([(200, 520), (200, 810)], fill=(238, 232, 220), width=8)
        d.line([(80, 665), (320, 665)], fill=(238, 232, 220), width=8)
        d.rectangle([0, 1460, W, H], fill=(56, 64, 88), outline=INK, width=4)
        if p > 0.14:
            bsc = ease_out_back(min(1.0, (p - 0.14) / 0.24), s=1.6)
            bx, by, br = 765, 745, int(192 * bsc)
            draw_glow_disc(d, bx, by, 320 * bsc, (255, 232, 146), max_alpha=84)
            d.ellipse([bx - br, by - br, bx + br, by + br], fill=(254, 244, 184), outline=INK, width=5)
            d.ellipse([545, 845, 583, 883], fill=(254, 244, 184), outline=INK, width=4)
            c_sp = heads.get("coach_raj")
            if c_sp and bsc > 0.65:
                paste_rotated(canvas, c_sp, bx, by - 10, scale=0.78 * bsc)
        draw_puppet(canvas, heads, x=350, foot_y=1675, scale=1.20, outfit="vk_home_grey", head_key="hero_grit", l_arm=(102, 4), r_arm=(-18, -110), t=t)

    # ---- S12: Responsibility Silhouette ----
    elif shot == 12:
        canvas.paste(make_gradient((58, 62, 108), (222, 154, 102)), (0, 0))
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_glow_disc(d, 540, 880, 390, (255, 214, 128), max_alpha=86)
        d.rectangle([0, 1340, W, H], fill=(42, 48, 62), outline=INK, width=4)
        draw_puppet(canvas, heads, x=540, foot_y=1675, scale=1.22, outfit="vk_white", head_key="hero_grit", l_arm=(132, -84), r_arm=(48, 84), r_prop="bat", r_prop_ang=10, t=t)

    # ---- S13: Misty Dawn Kotla Breather ----
    elif shot == 13:
        draw_stadium(canvas, (46, 56, 112), (146, 134, 152), (96, 88, 138), lights=True, moon=False, seed=13)
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_dust_motes(d, t, col=(246, 236, 212), max_alpha=95)

    # ---- S14: Karnataka Fast Bowlers ----
    elif shot == 14:
        draw_stadium(canvas, (48, 42, 86), (118, 72, 92), lights=True, seed=14)
        for ax, ay_off, sc in ((225, 20, 1.00), (855, 20, 1.00), (540, 0, 1.18)):
            pop = min(1.0, p / 0.22)
            draw_puppet(canvas, heads, x=ax, foot_y=1675 + int((1.0 - pop) * 140) + ay_off, scale=sc, outfit="karnataka", head_key="rival_bowl", l_arm=(128, -82), r_arm=(52, 82), t=t)

    # ---- S15: Silent Dressing Room ----
    elif shot == 15:
        d = draw_dressing_room(canvas)
        # Hanging plain white Test jersey (NO #18!)
        jx, jy = 540, 740
        pts = [(jx - 72, jy), (jx - 116, jy + 58), (jx - 82, jy + 82), (jx - 62, jy + 54), (jx - 62, jy + 178), (jx + 62, jy + 178), (jx + 62, jy + 54), (jx + 82, jy + 82), (jx + 116, jy + 58), (jx + 72, jy)]
        d.polygon(pts, fill=(246, 244, 238), outline=INK, width=5)
        draw_mood_vignette(canvas, strength=0.30, tint=(12, 18, 36))

    # ---- S16: Strapping Pads in White Jersey ----
    elif shot == 16:
        d = draw_dressing_room(canvas)
        draw_puppet(canvas, heads, x=320, foot_y=1675, scale=1.14, outfit="coach_track", head_key="coach_raj", l_arm=(102, 6), r_arm=(10, -18), t=t)
        draw_puppet(canvas, heads, x=720, foot_y=1675, scale=1.18, outfit="vk_white_pads", head_key="hero_grit", l_arm=(132, -84), r_arm=(48, 84), r_prop="bat", r_prop_ang=10, gloves=True, t=t)

    # ---- S17: Giant Two-Tone Mountains — Sirf Zid ----
    elif shot == 17:
        draw_stadium(canvas, (146, 78, 142), (232, 148, 68), (218, 118, 148), lights=True, seed=17)
        d = ImageDraw.Draw(canvas, "RGBA")
        d.polygon([(0, 1210), (310, 560), (310, 1210)], fill=(154, 124, 188), outline=INK, width=4)
        d.polygon([(310, 560), (650, 1210), (310, 1210)], fill=(98, 74, 142), outline=INK, width=4)
        d.polygon([(380, 1210), (760, 580), (760, 1210)], fill=(142, 112, 178), outline=INK, width=4)
        d.polygon([(760, 580), (1080, 1210), (760, 1210)], fill=(86, 62, 132), outline=INK, width=4)
        draw_polka_crowd(d, 980, 1180, seed=17)
        draw_cricket_pitch(d, 1210)
        draw_puppet(canvas, heads, x=540, foot_y=1675, scale=1.22, outfit="vk_white_pads", head_key="hero_grit", l_arm=(132, -84), r_arm=(48, 84), r_prop="bat", r_prop_ang=12, gloves=True, t=t)

    # ---- S18: Iconic Cover Drive + Bat Swoosh ----
    elif shot == 18:
        draw_stadium(canvas, (44, 58, 122), (118, 126, 172), lights=True, seed=18)
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_puppet(canvas, heads, x=835, foot_y=1565, scale=0.92, outfit="karnataka", head_key="rival_shock", l_arm=(102, 8), r_arm=(78, -8), t=t)
        sw = math.sin(p * math.pi) * 48
        if 0.18 < p < 0.72:
            d.arc([290, 920, 690, 1300], start=-115, end=-10, fill=(255, 232, 124, 165), width=14)
        draw_puppet(canvas, heads, x=390, foot_y=1675, scale=1.18, outfit="vk_white_pads", head_key="hero_grit", l_arm=(35, -35), r_arm=(18 - sw, -18), r_prop="bat", r_prop_ang=62 - sw, gloves=True, t=t)
        for tk in range(5):
            uk = max(0.0, p - tk * 0.035)
            bx = 470 + uk * 490
            by = 1140 - math.sin(uk * math.pi) * 210
            if tk > 0:
                rr = max(6, 20 - tk * 3)
                d.ellipse([bx - rr, by - rr, bx + rr, by + rr], fill=(255, 224, 138, 160 - tk * 30))
            else:
                d.ellipse([bx - 22, by - 22, bx + 22, by + 22], fill=(216, 44, 48), outline=INK, width=4)

    # ---- S19: 90 Runs — Follow-On Saved! ----
    elif shot == 19:
        draw_stadium(canvas, (132, 68, 142), (218, 118, 156), (192, 96, 152), lights=True, seed=19)
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_glow_disc(d, 800, 690, 270, (255, 226, 98), max_alpha=88)
        draw_puppet(canvas, heads, x=330, foot_y=1675, scale=1.18, outfit="vk_white_pads", head_key="hero_sad", l_arm=(128, -80), r_arm=(-42, -46), r_prop="bat", r_prop_ang=2, gloves=True, t=t)
        pop = ease_out_back(min(1.0, p / 0.24), s=1.7)
        if pop > 0.08:
            d.text((805, 680), "90", font=get_font(max(12, int(250 * pop))), fill=ARCH_GOLD, anchor="mm", stroke_width=14, stroke_fill=INK)
        if p > 0.28:
            draw_ink_rect(d, [585, 818, 1025, 926], fill=YELLOW_STRIP, width=5, radius=8)
            d.text((805, 875), "FOLLOW-ON SAVED", font=get_font(54), fill=INK, anchor="mm")
        draw_confetti(d, t)

    # ---- S20: Straight to Father's Final Farewell ----
    elif shot == 20:
        canvas.paste(make_gradient((48, 52, 92), (186, 128, 96)), (0, 0))
        d = ImageDraw.Draw(canvas, "RGBA")
        d.rectangle([0, 1420, W, H], fill=(42, 36, 46), outline=INK, width=4)
        draw_mood_vignette(canvas, strength=0.30, tint=(18, 16, 30))
        draw_puppet(canvas, heads, x=540, foot_y=1675, scale=1.20, outfit="vk_white", head_key="hero_cry", crying=True, l_arm=(108, 12), r_arm=(72, -12), t=t)

    # ---- S21: DELAYED REVEAL (~82%) — Royal Blue #18 + Golden Marquee Arch! ----
    elif shot == 21:
        canvas.paste(make_gradient((30, 50, 128), (104, 146, 222), (62, 98, 188), 0.55), (0, 0))
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_stars(d, t, alpha=210)
        draw_glow_disc(d, W // 2, 1020, 590, (255, 228, 112), max_alpha=88)
        acx, acy = W // 2, 1340
        for rw, rh, col in ((640, 1040, (42, 70, 162)), (555, 930, ARCH_GOLD), (465, 820, (54, 92, 186)), (380, 710, ARCH_GOLD), (295, 600, (118, 168, 242))):
            d.ellipse([acx - rw, acy - rh, acx + rw, acy + rh], fill=col, outline=INK, width=5)
        for rw, rh in ((510, 875), (338, 655)):
            for k in range(22):
                a = math.pi + k * (math.pi / 21)
                bx, by = acx + math.cos(a) * rw, acy + math.sin(a) * rh
                rr = 16 if math.sin(t * 9.0 + k * 0.9) > 0.45 else 11
                d.ellipse([bx - rr, by - rr, bx + rr, by + rr], fill=(255, 255, 232))
        d.rectangle([0, 1615, W, H], fill=(244, 214, 98), outline=INK, width=5)
        draw_puppet(canvas, heads, x=520, foot_y=1675, scale=1.24, outfit="vk_india_18", head_key="hero_smile", l_arm=(132, -84), r_arm=(-38, -50), r_prop="bat", r_prop_ang=2, gloves=True, t=t)
        draw_ink_rect(d, [80, 1178, W - 80, 1326], fill=(244, 198, 66), width=6, radius=18)
        draw_ink_rect(d, [94, 1192, W - 94, 1312], fill=(248, 212, 92), width=3, radius=12)
        d.text((W / 2, 1255), "VIRAT KOHLI", font=get_font(112), fill=INK, anchor="mm")
        for sx, sy, ph in ((140, 480, 0.0), (940, 500, 1.4), (240, 290, 2.5), (840, 310, 3.8)):
            draw_sparkle(d, sx, sy, 18 + 10 * math.sin(t * 6.5 + ph))
        draw_confetti(d, t)
        draw_dust_motes(d, t, col=(255, 246, 188), max_alpha=125)

    # ---- S22: Rock-Solid Turning Point ----
    elif shot == 22:
        draw_stadium(canvas, (144, 76, 148), (232, 148, 72), (192, 96, 142), lights=True, seed=22)
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_glow_disc(d, 540, 960, 400, (255, 224, 116), max_alpha=72)
        draw_puppet(canvas, heads, x=540, foot_y=1675, scale=1.24, outfit="vk_india_18", head_key="hero_grit", l_arm=(132, -84), r_arm=(48, 84), r_prop="bat", r_prop_ang=10, gloves=True, t=t)
        draw_confetti(d, t)

    # ---- S23: World Champion Trophy + Scooter Memory Callback! ----
    elif shot == 23:
        draw_stadium(canvas, (30, 48, 112), (88, 102, 162), lights=True, seed=23)
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_firework(d, 210, 540, t, 0.2, (255, 224, 96))
        draw_firework(d, 870, 540, t, 0.7, (132, 224, 255))
        draw_puppet(canvas, heads, x=540, foot_y=1675, scale=1.24, outfit="vk_india_top", head_key="hero_smile", l_arm=(112, -88), r_arm=(68, 88), t=t)
        tx, ty, sc_t = 540, 1218, 1.15
        tc = (248, 206, 52)
        draw_glow_disc(d, tx, ty - 40, 190, (255, 228, 104), max_alpha=72)
        d.rounded_rectangle([tx - 56 * sc_t, ty + 28 * sc_t, tx + 56 * sc_t, ty + 56 * sc_t], radius=6, fill=(78, 56, 36), outline=INK, width=4)
        d.polygon([(tx - 24 * sc_t, ty + 28 * sc_t), (tx + 24 * sc_t, ty + 28 * sc_t), (tx + 12 * sc_t, ty - 22 * sc_t), (tx - 12 * sc_t, ty - 22 * sc_t)], fill=tc, outline=INK, width=4)
        d.pieslice([tx - 62 * sc_t, ty - 124 * sc_t, tx + 62 * sc_t, ty + 4 * sc_t], start=0, end=180, fill=tc, outline=INK, width=4)
        d.arc([tx - 88 * sc_t, ty - 98 * sc_t, tx - 32 * sc_t, ty - 28 * sc_t], start=90, end=270, fill=tc, width=10)
        d.arc([tx + 32 * sc_t, ty - 98 * sc_t, tx + 88 * sc_t, ty - 28 * sc_t], start=270, end=90, fill=tc, width=10)
        d.ellipse([tx - 48 * sc_t, ty - 58 * sc_t, tx + 48 * sc_t, ty - 34 * sc_t], fill=(255, 232, 118), outline=INK, width=3)
        draw_confetti(d, t)

    # ---- S24: Dawn Horizon — Legend Born (Clean Banner-Free Closure!) ----
    elif shot == 24:
        k = min(1.0, max(0.0, (p - 0.06) / 0.72))
        sky_a = make_gradient((24, 34, 88), (64, 78, 134))
        sky_b = make_gradient((138, 62, 132), (232, 126, 128))
        sky_c = make_gradient((234, 148, 72), (254, 218, 118))
        sky_d = make_gradient((248, 206, 92), (255, 246, 192))
        sky = Image.blend(sky_a, sky_b, k / 0.34) if k < 0.34 else (Image.blend(sky_b, sky_c, (k - 0.34) / 0.34) if k < 0.68 else Image.blend(sky_c, sky_d, (k - 0.68) / 0.32))
        canvas.paste(sky, (0, 0))
        d = ImageDraw.Draw(canvas, "RGBA")
        if k < 0.55:
            draw_stars(d, t, alpha=int(210 * (1.0 - k / 0.55)))
        sun_y = 1200 - k * 410
        draw_glow_disc(d, 540, sun_y, 390, (255, 216, 86), max_alpha=int(65 + 115 * k))
        d.ellipse([330, sun_y - 210, 750, sun_y + 210], fill=(255, 238, 108, int(90 + 165 * k)))
        draw_cricket_pitch(d, 1240)
        draw_puppet(canvas, heads, x=540, foot_y=1675, scale=1.22, outfit="vk_india_top", head_key="hero_smile", l_arm=(112 + k * 64, 0), r_arm=(68 - k * 64, 0), t=t)
        draw_dust_motes(d, t, col=(255, 246, 186), max_alpha=int(60 + 95 * k), speed_mul=0.85)

    return canvas


def render_frame_full(sc: dict, t: float, heads: dict[str, Image.Image]) -> Image.Image:
    fr = render_stage(sc["shot"], t, sc["dur"], heads)
    fr = apply_cinema_drift(fr, t, sc["dur"], mode=DRIFT_MODE.get(sc["shot"], "push"), focus_y=0.45)
    fr = apply_paper_emboss(fr)
    sc_ov = dict(sc, top_strip="", top_strip_2="") if sc["shot"] == 24 else sc
    fr = apply_overlays(fr, sc_ov, t, sc["dur"])
    return fr


def render_scene_worker(task: dict) -> str:
    idx, sc, prev_sc = task["idx"], task["sc"], task["prev_sc"]
    n_frames, prev_n = task["n_frames"], task["prev_n"]
    heads = load_virat_heads()
    prev_last = render_frame_full(prev_sc, (prev_n - 1) / FPS, heads) if (idx > 0 and prev_sc is not None) else None
    out_clip = CLIPS_DIR / f"seg_{idx:02d}.mp4"
    ff = subprocess.Popen(
        [
            "ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
            "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-vf", "cas=0.28",
            "-c:v", "libx264", "-preset", "medium", "-crf", "15",
            "-maxrate", "10000k", "-bufsize", "20000k",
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
    heads = load_virat_heads()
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
    print(f"[RENDER] Rendering {len(scenes)} Virat scenes ({sum(frame_counts)} frames, {sum(frame_counts)/FPS:.2f}s) on {workers} cores...", flush=True)
    with ProcessPoolExecutor(max_workers=workers) as ex:
        seg_files = list(ex.map(render_scene_worker, tasks))

    concat_txt = CLIPS_DIR / "concat.txt"
    concat_txt.write_text("\n".join(f"file '{sf}'" for sf in seg_files) + "\n", encoding="utf-8")

    total_dur = sum(frame_counts) / float(FPS)
    wipe_times = [sf / float(FPS) for sf in start_frames[1:]]
    pivot_s = start_frames[12] / float(FPS)
    reveal_s = start_frames[20] / float(FPS)
    sfx_events = {
        "heartbeat": [
            start_frames[0] / float(FPS) + 0.15,
            start_frames[6] / float(FPS) + 0.25,
            start_frames[9] / float(FPS) + 0.15,
            start_frames[9] / float(FPS) + 0.90,
        ],
        "bat_crack": [start_frames[17] / float(FPS) + 0.65],
        "reveal_chime": [start_frames[20] / float(FPS) + 0.08],
    }
    master_wav = WORK_DIR / "voice_with_bgm_master.wav"
    print("[AUDIO] Mixing warm acoustic ballad BGM + story SFX & mastering to -14.1 LUFS...", flush=True)
    mix_xerox_audio(WORK_DIR / "voice_track.wav", total_dur, master_wav, wipe_times=wipe_times, pivot_s=pivot_s, reveal_s=reveal_s, sfx_events=sfx_events)

    subprocess.run(
        [
            "ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(concat_txt),
            "-i", str(master_wav),
            "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", str(OUT_MP4),
        ],
        check=True,
    )
    print(f"[DONE] Rendered {OUT_MP4} ({OUT_MP4.stat().st_size/1e6:.2f} MB, {total_dur:.2f}s) in {time.time() - t0:.1f}s")

    qa_dir = WORK_DIR / "qa_frames"
    qa_dir.mkdir(exist_ok=True)
    items = []
    for i, sc in enumerate(scenes):
        im = render_frame_full(sc, sc["dur"] * 0.56, heads)
        im.save(qa_dir / f"s{sc['shot']:02d}.png")
        st_s = start_frames[i] / float(FPS)
        items.append((f"S{sc['shot']:02d} {st_s:.1f}-{st_s+sc['dur']:.1f}s", im))
    make_contact_sheet(items[:12], WORK_DIR / "our_contact_sheet_1.png", cols=4)
    make_contact_sheet(items[12:], WORK_DIR / "our_contact_sheet_2.png", cols=4)
    print("[QA] Saved our_contact_sheet_1.png, our_contact_sheet_2.png, and qa_frames/s01..s24.png")
    return 0


if __name__ == "__main__":
    sys.exit(main())
