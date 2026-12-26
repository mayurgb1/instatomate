"""Render the 24-shot 1:1 Xerox-copy Jemimah Rodrigues Reel (`make_jemimah_xerox.py`).

Uses:
  - tools/puppet_reel/out/jemimah_xerox/timeline.json + voice_track.wav
  - tools/puppet_reel/out/jemimah_xerox/heads_raw/{hero_adult_2x2,family_2x2,cast_2x2}.png
  - tools/puppet_reel/xerox_engine.py

Outputs:
  - tools/puppet_reel/out/jemimah_xerox/Jemimah_Rodrigues_Xerox.mp4 (1080x1920, 30fps, H.264/AAC, -14.1 LUFS)
  - tools/puppet_reel/out/jemimah_xerox/our_contact_sheet_1.png (S01..S12)
  - tools/puppet_reel/out/jemimah_xerox/our_contact_sheet_2.png (S13..S24)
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
    load_head_bank,
    make_gradient,
    mix_xerox_audio,
    paste_rotated,
    xerox_torn_wipe,
)

WORK_DIR = HERE / "out" / "jemimah_xerox"
RAW_HEADS = WORK_DIR / "heads_raw"
CLIPS_DIR = WORK_DIR / "clips_v3"
OUT_MP4 = WORK_DIR / "Jemimah_Rodrigues_Xerox_v3.mp4"

# Per-shot cinema camera drift plan ("push", "push_deep", "pull")
DRIFT_MODE = {
    1: "push_deep", 2: "push", 3: "push", 4: "pull",
    5: "push_deep", 6: "push", 7: "pull", 8: "push",
    9: "push", 10: "push_deep", 11: "push", 12: "pull",
    13: "pull", 14: "push_deep", 15: "push", 16: "push_deep",
    17: "push_deep", 18: "push", 19: "pull", 20: "pull",
    21: "pull", 22: "push_deep", 23: "pull", 24: "pull",
}

# Precomputed deterministic confetti & star seeds (consistent across parallel workers!)
_RND = random.Random(2025)
CONF_COLS = [(248, 212, 54), (242, 92, 68), (53, 108, 249), (248, 246, 242), (76, 198, 128), (192, 118, 232)]
CONFETTI = [(_RND.uniform(20, W - 20), _RND.uniform(-300, H), _RND.uniform(190, 380), _RND.uniform(12, 22), _RND.choice(CONF_COLS), _RND.uniform(0, 6.28)) for _ in range(44)]
STARS = [(_RND.uniform(30, W - 30), _RND.uniform(40, 820), _RND.uniform(2, 5)) for _ in range(42)]


def draw_stars(d: ImageDraw.ImageDraw, t: float, alpha: int = 210):
    for i, (sx, sy, sr) in enumerate(STARS):
        tw = 0.65 + 0.35 * math.sin(t * 2.8 + i * 1.1)
        r = max(1.5, sr * tw)
        d.ellipse([sx - r, sy - r, sx + r, sy + r], fill=(255, 250, 224, alpha))


def draw_confetti(d: ImageDraw.ImageDraw, t: float, start_y_boost: float = 0.0):
    for x, y0, spd, sz, col, ph in CONFETTI:
        yy = (y0 + start_y_boost + t * spd) % (H + 260) - 120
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
        x0 = cx + math.cos(a) * rad * 0.45
        y0 = cy + math.sin(a) * rad * 0.45
        x1 = cx + math.cos(a) * rad
        y1 = cy + math.sin(a) * rad
        d.line([(x0, y0), (x1, y1)], fill=c_rgba, width=5)
        d.ellipse([x1 - 5, y1 - 5, x1 + 5, y1 + 5], fill=(255, 252, 240, int(255 * fade)))


def draw_locker_room_bg(canvas: Image.Image, d: ImageDraw.ImageDraw, hanging_jersey: bool = True, bench: bool = True):
    # Steel-blue locker doors
    canvas.paste(make_gradient((27, 62, 131), (56, 114, 196), (62, 124, 203), 0.45), (0, 0))
    d = ImageDraw.Draw(canvas, "RGBA")
    d.rectangle([0, 0, W, 420], fill=(27, 58, 124))
    # Locker grid (5 lockers across width + subtle painterly vertical brush sheen!)
    lw = W // 5
    for k in range(6):
        lx = k * lw
        lcol = (58, 124, 208) if k % 2 == 0 else (46, 104, 184)
        d.rectangle([lx, 410, lx + lw, 1460], fill=lcol, outline=INK, width=4)
        d.rectangle([lx + 10, 420, lx + 34, 1445], fill=(82, 146, 224, 72))
        d.rectangle([lx + lw - 28, 420, lx + lw - 6, 1445], fill=(24, 54, 108, 68))
        # Vents
        for vy in (475, 500, 525):
            d.line([(lx + 36, vy), (lx + lw - 36, vy)], fill=(28, 62, 120), width=6)
        # Brass latch
        d.ellipse([lx + lw - 36, 912, lx + lw - 16, 938], fill=(246, 208, 68), outline=INK, width=3)
    # Hanging #5 mini jersey on right locker
    if hanging_jersey:
        jx, jy = 895, 760
        pts = [(jx - 56, jy), (jx - 90, jy + 46), (jx - 64, jy + 66), (jx - 48, jy + 42),
               (jx - 48, jy + 136), (jx + 48, jy + 136), (jx + 48, jy + 42),
               (jx + 64, jy + 66), (jx + 90, jy + 46), (jx + 56, jy)]
        d.polygon(pts, fill=INDIA_BLUE, outline=INK, width=4)
        d.text((jx, jy + 74), "5", font=get_font(62), fill=(252, 250, 246), anchor="mm", stroke_width=3, stroke_fill=INK)
    # Floor
    d.rectangle([0, 1460, W, H], fill=(74, 82, 104), outline=INK, width=4)
    # Wooden bench + wood-grain lines + kit bag + bat
    if bench:
        d.rectangle([0, 1348, W, 1416], fill=(168, 114, 62), outline=INK, width=4)
        for gy in (1366, 1384, 1400):
            d.line([(0, gy), (W, gy + (4 if gy == 1384 else -2))], fill=(128, 82, 42, 130), width=3)
        d.rectangle([48, 1416, 90, 1580], fill=(126, 82, 42), outline=INK, width=4)
        d.rectangle([990, 1416, 1032, 1580], fill=(126, 82, 42), outline=INK, width=4)
        # Red cricket kit bag
        draw_ink_rect(d, [80, 1254, 290, 1356], fill=(224, 72, 58), width=4, radius=24)
        d.line([(132, 1254), (132, 1356)], fill=(156, 42, 34), width=5)
        d.line([(238, 1254), (238, 1356)], fill=(156, 42, 34), width=5)
        # Bat handle poking out
        d.polygon([(256, 1260), (274, 1260), (330, 1170), (312, 1164)], fill=(216, 182, 112), outline=INK, width=3)


def draw_trees_row(d: ImageDraw.ImageDraw, y_base: int, seed: int = 1):
    rnd = random.Random(seed)
    for x in range(40, W + 40, 150):
        tr_h = rnd.randint(150, 210)
        d.rectangle([x - 16, y_base - tr_h, x + 16, y_base], fill=(122, 86, 56), outline=INK, width=3)
        r = rnd.randint(84, 106)
        c = rnd.choice([(78, 166, 86), (92, 182, 92), (66, 148, 78)])
        d.ellipse([x - r, y_base - tr_h - r + 24, x + r, y_base - tr_h + r * 0.65], fill=c, outline=INK, width=4)


def draw_stadium_backdrop(canvas: Image.Image, top_rgb, bot_rgb, mid_rgb=None, *, lights: bool = True, crowd: bool = True, moon: bool = False, seed: int = 11):
    canvas.paste(make_gradient(top_rgb, bot_rgb, mid_rgb, 0.45), (0, 0))
    d = ImageDraw.Draw(canvas, "RGBA")
    if moon:
        draw_glow_disc(d, 220, 480, 175, (255, 248, 210), max_alpha=80)
        d.ellipse([160, 420, 280, 540], fill=(255, 252, 224))
    if lights:
        # Volumetric sweeping stadium floodlight beams!
        draw_spotlight_cone(d, 108, 468, 480, 1380, 44, 290, (255, 248, 206), alpha=24)
        draw_spotlight_cone(d, 972, 468, 600, 1380, 44, 290, (255, 248, 206), alpha=24)
        draw_floodlight(d, 108, 430, 960)
        draw_floodlight(d, 972, 430, 960)
    if crowd:
        draw_polka_crowd(d, 870, 1180, seed=seed)
    draw_cricket_pitch(d, 1210)
    return d


# ---------------------------------------------------------------------------
# All 24 Dedicated Animated Stage Sets (S01..S24)
# ---------------------------------------------------------------------------
def render_stage(shot: int, t: float, dur: float, heads: dict[str, Image.Image]) -> Image.Image:
    p = min(1.0, max(0.0, t / max(0.01, dur)))
    canvas = Image.new("RGB", (W, H), (40, 60, 110))
    d = ImageDraw.Draw(canvas, "RGBA")

    # ---- S01: Locker Room Hook — Crying #5 ----
    if shot == 1:
        draw_locker_room_bg(canvas, d)
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        od = ImageDraw.Draw(ov)
        draw_spotlight_cone(od, 540, 0, 540, 1520, 160, 430, (190, 224, 255), alpha=26)
        draw_dust_motes(od, t, col=(218, 236, 255), max_alpha=95, speed_mul=0.7)
        canvas.paste(Image.alpha_composite(canvas.convert("RGBA"), ov).convert("RGB"))
        draw_mood_vignette(canvas, strength=0.28, tint=(12, 20, 48))
        draw_puppet(
            canvas, heads, x=540, foot_y=1675, scale=1.24, outfit="india_5",
            head_key="hero_cry", head_tilt=math.sin(t * 2.2) * 3.0,
            l_arm=(132, -84), r_arm=(48, 84), crying=True, t=t,
        )

    # ---- S02: Childhood Street — Bowling to 2 Brothers ----
    elif shot == 2:
        canvas.paste(make_gradient((236, 206, 104), (247, 235, 160)), (0, 0))
        d = ImageDraw.Draw(canvas, "RGBA")
        # Glowing warm sun + clouds
        draw_glow_disc(d, 845, 255, 210, (255, 236, 130), max_alpha=92)
        d.ellipse([780, 190, 910, 320], fill=(255, 244, 152))
        draw_paper_cloud(d, 220 + t * 24, 340, 1.0)
        # Pastel neighborhood buildings
        houses = [(0, 560, 260, 1040, (238, 178, 152)), (260, 610, 510, 1040, (176, 212, 228)),
                  (510, 540, 790, 1040, (242, 214, 146)), (790, 590, 1080, 1040, (198, 224, 186))]
        for x0, y0, x1, y1, col in houses:
            draw_ink_rect(d, [x0, y0, x1, y1], fill=col, width=4)
            for wy in (y0 + 70, y0 + 210):
                for wx in (x0 + 44, x0 + 138):
                    if wx + 56 < x1:
                        draw_ink_rect(d, [wx, wy, wx + 52, wy + 72], fill=(242, 244, 248), width=3)
        # Clothesline
        d.line([(240, 740), (790, 760)], fill=INK, width=3)
        for cx, ccol in ((330, (242, 112, 102)), (440, (250, 248, 242)), (555, (108, 178, 240)), (660, (248, 208, 68))):
            d.rectangle([cx, 746, cx + 68, 840], fill=ccol, outline=INK, width=3)
        # Street ground
        d.rectangle([0, 1040, W, H], fill=(224, 202, 162), outline=INK, width=4)
        # Two brothers right
        draw_puppet(canvas, heads, x=710, foot_y=1540, scale=0.86, outfit="bro_red", head_key="bro_stern", l_arm=(112, 24), r_arm=(48, -68), r_prop="bat", r_prop_ang=-15, t=t)
        draw_puppet(canvas, heads, x=885, foot_y=1540, scale=0.84, outfit="bro_blue", head_key="bro_smile", l_arm=(106, -12), r_arm=(72, 10), t=t + 0.5)
        # Young girl bowling left (animated swinging arm + red ball with subtle trail!)
        swing = -90 + math.sin(t * 5.4) * 58
        draw_puppet(canvas, heads, x=290, foot_y=1580, scale=0.92, outfit="child_yellow", head_key="child_smile", l_arm=(150, -35), r_arm=(swing, 12), t=t)
        bu = (t * 0.9) % 1.0
        for tk in range(3):
            uk = max(0.0, bu - tk * 0.05)
            bx = 360 + uk * 330
            by = 1090 - math.sin(math.pi * uk) * 140
            if tk > 0:
                d.ellipse([bx - 16, by - 16, bx + 16, by + 16], fill=(246, 122, 112, 90))
            else:
                d.ellipse([bx - 22, by - 22, bx + 22, by + 22], fill=(216, 44, 48), outline=INK, width=4)
        draw_dust_motes(d, t, col=(255, 246, 198), max_alpha=120)

    # ---- S03: Papa = Coach (Practice Nets) ----
    elif shot == 3:
        canvas.paste(make_gradient((174, 218, 236), (244, 246, 244)), (0, 0))
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_glow_disc(d, 860, 210, 190, (255, 240, 148), max_alpha=88)
        d.ellipse([800, 150, 920, 270], fill=(255, 244, 158))
        draw_paper_cloud(d, 250 + t * 18, 290, 0.95)
        draw_trees_row(d, 1080, seed=4)
        # Practice net grid
        d.rectangle([60, 560, 1020, 1080], outline=(84, 90, 96), width=5)
        for nx in range(110, 1020, 68):
            d.line([(nx, 560), (nx, 1080)], fill=(116, 122, 130), width=2)
        for ny in range(620, 1080, 68):
            d.line([(60, ny), (1020, ny)], fill=(116, 122, 130), width=2)
        d.rectangle([0, 1080, W, H], fill=(122, 186, 106), outline=INK, width=4)
        d.polygon([(180, 1140), (900, 1140), (1020, H), (60, H)], fill=PITCH_TAN, outline=INK, width=3)
        bat_sw = 25 + math.sin(t * 5.2) * 32
        draw_puppet(canvas, heads, x=320, foot_y=1580, scale=0.92, outfit="child_yellow", head_key="child_smile", l_arm=(64, -45), r_arm=(32, -25), r_prop="bat", r_prop_ang=bat_sw, t=t)
        draw_puppet(canvas, heads, x=760, foot_y=1560, scale=1.02, outfit="dad_teal", head_key="dad_young", l_arm=(145, -18), r_arm=(75, 14), t=t + 0.4)
        bu = (t * 1.1) % 1.0
        bx = 680 - bu * 280
        by = 1130 + abs(math.sin(bu * 3.14)) * -95
        d.ellipse([bx - 18, by - 18, bx + 18, by + 18], fill=(216, 44, 48), outline=INK, width=3)
        draw_dust_motes(d, t, col=(255, 252, 224), max_alpha=100)

    # ---- S04: Hockey + Bat Dual Sport ----
    elif shot == 4:
        canvas.paste(make_gradient((113, 198, 236), (242, 246, 246)), (0, 0))
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_glow_disc(d, 860, 210, 190, (255, 242, 148), max_alpha=85)
        d.ellipse([800, 150, 920, 270], fill=(255, 242, 148))
        draw_paper_cloud(d, 220 + t * 20, 320, 1.05)
        draw_trees_row(d, 1080, seed=9)
        d.rectangle([0, 1080, W, H], fill=(82, 196, 118), outline=INK, width=4)
        # Goal net subtle
        d.rectangle([300, 960, 780, 1080], outline=(248, 248, 242), width=6)
        raise_l = -108 - 18 * math.sin(min(1.0, p * 2.0) * math.pi)
        raise_r = -65 if p < 0.46 else (-78 - 22 * math.sin((p - 0.46) * 3.0))
        draw_puppet(
            canvas, heads, x=540, foot_y=1610, scale=1.02, outfit="child_yellow",
            head_key="child_smile", l_arm=(raise_l, -10), r_arm=(raise_r, 8),
            l_prop="hockey", l_prop_ang=-15, r_prop="bat", r_prop_ang=18, t=t,
        )
        draw_dust_motes(d, t, col=(255, 250, 218), max_alpha=95)

    # ---- S05: 2022 Dropped (Squad Checklist fills green ticks + red ?) ----
    elif shot == 5:
        canvas.paste(make_gradient((98, 114, 142), (144, 160, 186)), (0, 0))
        d = ImageDraw.Draw(canvas, "RGBA")
        d.rectangle([0, 1460, W, H], fill=(78, 82, 102), outline=INK, width=4)
        # Squad checklist board right
        bx0, by0, bx1, by1 = 510, 560, 1010, 1280
        draw_ink_rect(d, [bx0 + 8, by0 + 10, bx1 + 8, by1 + 10], fill=(0, 0, 0, 80), outline=(0, 0, 0, 0), width=0, radius=10)
        draw_ink_rect(d, [bx0, by0, bx1, by1], fill=(248, 246, 240), width=5, radius=10)
        draw_ink_rect(d, [bx0, by0, bx1, by0 + 96], fill=INDIA_BLUE, width=4, radius=8)
        d.text(((bx0 + bx1) / 2, by0 + 50), "WORLD CUP 2022", font=get_font(56), fill=(252, 250, 246), anchor="mm")
        for r in range(6):
            ry = by0 + 165 + r * 92
            if r == 3:
                d.rectangle([bx0 + 26, ry - 30, bx1 - 26, ry + 30], fill=(248, 232, 198), outline=INK, width=3)
                if p > 0.52:
                    d.text(((bx0 + bx1) / 2, ry + 2), "?", font=get_font(62), fill=ACTIVE_RED, anchor="mm")
            else:
                d.line([(bx0 + 42, ry), (bx1 - 110, ry)], fill=(176, 180, 192), width=12)
                if p > (r + 1) * 0.08:
                    # Crisp green checkmark
                    cx, cy = bx1 - 66, ry
                    d.line([(cx - 18, cy + 2), (cx - 4, cy + 16), (cx + 22, cy - 16)], fill=(48, 178, 72), width=10, joint="curve")
        draw_puppet(
            canvas, heads, x=285, foot_y=1620, scale=0.98, outfit="purple_casual",
            head_key="hero_cry" if p > 0.55 else "hero_sad", l_arm=(102, 8), r_arm=(78, -8),
            crying=(p > 0.55), t=t,
        )

    # ---- S06: Mehnat (Multi-Depth Rain + Puddle Ripples + Tire Drill) ----
    elif shot == 6:
        canvas.paste(make_gradient((46, 72, 134), (92, 134, 186)), (0, 0))
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_paper_cloud(d, 260 - t * 8, 410, 1.35, fill=(68, 92, 138))
        draw_paper_cloud(d, 740 + t * 6, 390, 1.45, fill=(58, 82, 128))
        draw_trees_row(d, 1080, seed=13)
        d.rectangle([0, 1080, W, H], fill=(56, 138, 114), outline=INK, width=4)
        # Puddle ripple rings on wet grass
        for rx, ry, ph in ((190, 1690, 0.0), (470, 1730, 0.35), (840, 1670, 0.68)):
            ru = (t * 0.9 + ph) % 1.0
            rw, rh = 18 + ru * 76, 5 + ru * 18
            d.ellipse([rx - rw, ry - rh, rx + rw, ry + rh], outline=(212, 238, 255, int(145 * (1 - ru))), width=3)
        # Tire on rope dragged behind
        tx_pos = 210 + math.sin(t * 2.0) * 14
        d.ellipse([tx_pos - 72, 1538, tx_pos + 72, 1622], fill=(42, 44, 52), outline=INK, width=5)
        d.ellipse([tx_pos - 36, 1558, tx_pos + 36, 1602], fill=(56, 138, 114), outline=INK, width=4)
        d.line([(tx_pos + 56, 1560), (520, 1220)], fill=(214, 194, 148), width=7)
        lean = math.sin(t * 5.0) * 16
        draw_puppet(
            canvas, heads, x=550, foot_y=1610, scale=1.02, outfit="orange_train",
            head_key="hero_sad", head_tilt=-4, l_arm=(128 + lean, -35), r_arm=(58 - lean, 35), t=t,
        )
        # Multi-depth falling slanted rain streaks (far fine + near bold!)
        rnd = random.Random(31)
        for k in range(32):
            rx = (rnd.uniform(0, W) - t * 180) % W
            ry = (rnd.uniform(0, H) + t * 760) % H
            d.line([(rx, ry), (rx - 14, ry + 42)], fill=(198, 224, 248, 95), width=2)
        for k in range(28):
            rx = (rnd.uniform(0, W) - t * 290) % W
            ry = (rnd.uniform(0, H) + t * 1180) % H
            d.line([(rx, ry), (rx - 22, ry + 72)], fill=(226, 242, 255, 168), width=3)
        draw_mood_vignette(canvas, strength=0.22, tint=(18, 28, 52))

    # ---- S07: 2025 Ghar Ka World Cup Spotlight ----
    elif shot == 7:
        draw_stadium_backdrop(canvas, (118, 62, 142), (222, 134, 156), (176, 98, 158), seed=7)
        d = ImageDraw.Draw(canvas, "RGBA")
        # Glowing vertical pink-gold stage spotlight beam!
        d.polygon([(190, 0), (890, 0), (800, 1620), (280, 1620)], fill=(255, 224, 168, 92))
        wave_ang = -112 + math.sin(t * 7.5) * 18
        draw_puppet(
            canvas, heads, x=540, foot_y=1615, scale=1.04, outfit="india_5_pads",
            head_key="hero_smile", l_arm=(118, -68), r_arm=(wave_ang, -18),
            l_prop="bat", l_prop_ang=22, gloves=True,
        )
        draw_confetti(d, t)

    # ---- S08: Two Ducks (0  0) ----
    elif shot == 8:
        draw_stadium_backdrop(canvas, (186, 220, 238), (242, 242, 238), lights=False, seed=8)
        d = ImageDraw.Draw(canvas, "RGBA")
        d.ellipse([790, 440, 910, 560], fill=(255, 244, 152))
        draw_paper_cloud(d, 260, 470, 1.0)
        # Giant white-outlined 0s popping sequentially!
        if p > 0.10:
            sc_l = min(1.0, (p - 0.10) / 0.14)
            d.text((235, 580), "0", font=get_font(int(360 * sc_l)), fill=(252, 250, 246), anchor="mm", stroke_width=14, stroke_fill=INK)
        if p > 0.36:
            sc_r = min(1.0, (p - 0.36) / 0.14)
            d.text((845, 580), "0", font=get_font(int(360 * sc_r)), fill=(252, 250, 246), anchor="mm", stroke_width=14, stroke_fill=INK)
        draw_puppet(
            canvas, heads, x=540, foot_y=1615, scale=1.04, outfit="india_5_pads",
            head_key="hero_sad", l_arm=(108, -28), r_arm=(72, 28), l_prop="bat", l_prop_ang=-14, gloves=True,
        )

    # ---- S09: Dropped Again — Holding Water Bottles ----
    elif shot == 9:
        draw_stadium_backdrop(canvas, (236, 188, 104), (246, 242, 182), lights=False, seed=9)
        d = ImageDraw.Draw(canvas, "RGBA")
        d.ellipse([790, 390, 910, 510], fill=(255, 248, 168))
        draw_paper_cloud(d, 260, 450, 0.95)
        # Dugout canopy behind left
        d.rectangle([0, 760, 490, 792], fill=INDIA_BLUE, outline=INK, width=4)
        d.rectangle([38, 792, 58, 1280], fill=(176, 184, 198), outline=INK, width=3)
        d.rectangle([422, 792, 442, 1280], fill=(176, 184, 198), outline=INK, width=3)
        # 3 teammates standing right watching
        for idx_m, (mx, hk) in enumerate(((730, "mate_pony"), (860, "mate_braid"), (975, "mate_pony"))):
            draw_puppet(canvas, heads, x=mx, foot_y=1470, scale=0.68, outfit="india_plain", head_key=hk, l_arm=(102, 4), r_arm=(78, -4))
        draw_puppet(
            canvas, heads, x=300, foot_y=1620, scale=1.02, outfit="yellow_bib",
            head_key="hero_cry" if p > 0.45 else "hero_sad",
            l_arm=(128, -56), r_arm=(52, 56), l_prop="bottle", r_prop="bottle",
            crying=(p > 0.45), t=t,
        )

    # ---- S10: Anxiety Vortex (Thick Painterly Brush Swirls + Hands Gripping Hair!) ----
    elif shot == 10:
        canvas.paste(make_gradient((46, 32, 74), (92, 64, 138)), (0, 0))
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_stars(d, t, alpha=110)
        d.rectangle([0, 1460, W, H], fill=(38, 28, 60), outline=INK, width=4)
        # Pulsing radial lavender anxiety aura
        pulse = 0.85 + 0.15 * math.sin(t * 10.5)
        draw_glow_disc(d, 540, 690, 440 * pulse, (168, 118, 232), max_alpha=95)
        # Thick painterly swirling purple/white brush vortex behind head!
        cx, cy = 540, 660
        for ring in range(7):
            r = 152 + ring * 54
            a0 = (t * 185 * (1 if ring % 2 == 0 else -1) + ring * 52) % 360
            col = (232, 214, 255, max(55, 220 - ring * 22)) if ring % 2 == 0 else (154, 112, 218, 185)
            d.arc([cx - r, cy - r * 0.56, cx + r, cy + r * 0.56], start=a0, end=a0 + 250, fill=col, width=max(6, 22 - ring * 2))
        draw_mood_vignette(canvas, strength=0.34, tint=(18, 10, 32))
        draw_puppet(
            canvas, heads, x=540, foot_y=1675, scale=1.22, outfit="purple_casual",
            head_key="hero_shock", head_tilt=math.sin(t * 12.0) * 3.0,
            l_arm=(-128, 74), r_arm=(-52, -74), t=t,
        )

    # ---- S11: Maa Ko Phone (Warm Golden Thought-Bubble Lamp Glow!) ----
    elif shot == 11:
        canvas.paste(make_gradient((30, 68, 102), (72, 118, 152)), (0, 0))
        d = ImageDraw.Draw(canvas, "RGBA")
        # Night window left + moon glow
        draw_ink_rect(d, [90, 520, 340, 810], fill=(28, 46, 92), width=5, radius=6)
        draw_glow_disc(d, 255, 620, 95, (255, 242, 168), max_alpha=80)
        d.ellipse([215, 580, 295, 660], fill=(255, 246, 178))
        d.line([(215, 520), (215, 810)], fill=(238, 232, 220), width=8)
        d.line([(90, 665), (340, 665)], fill=(238, 232, 220), width=8)
        d.rectangle([0, 1460, W, H], fill=(56, 64, 88), outline=INK, width=4)
        # Warm golden thought bubble with spring-overshoot pop + glowing aura!
        if p > 0.14:
            bsc = ease_out_back(min(1.0, (p - 0.14) / 0.24), s=1.6)
            bx, by, br = 765, 760, int(198 * bsc)
            draw_glow_disc(d, bx, by, 330 * bsc, (255, 232, 146), max_alpha=86)
            d.ellipse([bx - br, by - br, bx + br, by + br], fill=(254, 244, 184), outline=INK, width=5)
            d.ellipse([540, 860, 578, 898], fill=(254, 244, 184), outline=INK, width=4)
            mom_sp = heads.get("mom_concern")
            if mom_sp and bsc > 0.65:
                paste_rotated(canvas, mom_sp, bx, by - 12, scale=0.82 * bsc)
        draw_mood_vignette(canvas, strength=0.22, tint=(14, 22, 42))
        draw_puppet(
            canvas, heads, x=350, foot_y=1620, scale=1.02, outfit="purple_casual",
            head_key="hero_cry", l_arm=(102, 4), r_arm=(-18, -110), crying=True, t=t,
        )

    # ---- S12: Saheliyan Bench ----
    elif shot == 12:
        canvas.paste(make_gradient((126, 48, 122), (206, 102, 134), (168, 74, 128), 0.5), (0, 0))
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_trees_row(d, 1180, seed=12)
        d.rectangle([0, 1180, W, H], fill=(62, 152, 86), outline=INK, width=4)
        # Park bench behind
        draw_ink_rect(d, [80, 1290, 1000, 1356], fill=(138, 112, 148), width=4)
        d.rectangle([130, 1356, 158, 1560], fill=(98, 78, 108), outline=INK, width=3)
        d.rectangle([922, 1356, 950, 1560], fill=(98, 78, 108), outline=INK, width=3)
        # Two teammates slide in quietly beside her
        sl = min(1.0, p / 0.35)
        ease = 1.0 - (1.0 - sl) ** 3
        draw_puppet(canvas, heads, x=140 + 95 * ease, foot_y=1600, scale=0.92, outfit="india_plain", head_key="mate_pony", l_arm=(100, 4), r_arm=(78, -4))
        draw_puppet(canvas, heads, x=940 - 95 * ease, foot_y=1600, scale=0.92, outfit="india_plain", head_key="mate_braid", l_arm=(102, 4), r_arm=(80, -4))
        draw_puppet(canvas, heads, x=540, foot_y=1610, scale=0.98, outfit="india_5", head_key="hero_cry", l_arm=(102, 8), r_arm=(78, -8), crying=True, t=t)

    # ---- S13: Semifinal Empty Stadium Breather ----
    elif shot == 13:
        draw_stadium_backdrop(canvas, (34, 46, 98), (74, 88, 138), lights=True, crowd=True, moon=True, seed=13)
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_stars(d, t, alpha=190)

    # ---- S14: Saamne Australia (3 intimidating rivals) ----
    elif shot == 14:
        draw_stadium_backdrop(canvas, (38, 48, 98), (82, 92, 142), lights=True, crowd=True, moon=True, seed=14)
        for ax, ay_off, sc in ((230, 20, 0.90), (850, 20, 0.90), (540, 0, 1.04)):
            pop = min(1.0, p / 0.22)
            draw_puppet(canvas, heads, x=ax, foot_y=1620 + int((1.0 - pop) * 140) + ay_off, scale=sc, outfit="aus_yellow", head_key="aus_stern", l_arm=(128, -86), r_arm=(52, 86))

    # ---- S15: Shower Room Knock ("JEMI! JALDI!") ----
    elif shot == 15:
        canvas.paste(make_gradient((102, 178, 182), (156, 218, 222)), (0, 0))
        d = ImageDraw.Draw(canvas, "RGBA")
        # Tile grid
        for tx in range(0, W, 120):
            d.line([(tx, 0), (tx, 1480)], fill=(122, 194, 198), width=2)
        for ty in range(0, 1480, 120):
            d.line([(0, ty), (W, ty)], fill=(122, 194, 198), width=2)
        d.rectangle([0, 1480, W, H], fill=(92, 136, 152), outline=INK, width=4)
        # Shower door right
        draw_ink_rect(d, [500, 620, 930, 1500], fill=(236, 232, 218), width=6, radius=10)
        draw_ink_rect(d, [615, 790, 815, 868], fill=INDIA_BLUE, width=4, radius=6)
        d.text((715, 830), "SHOWER", font=get_font(46), fill=(252, 250, 246), anchor="mm")
        d.ellipse([534, 1080, 566, 1112], fill=(246, 208, 68), outline=INK, width=3)
        # Animated steam puffs rising above door
        for k in range(5):
            su = (t * 0.8 + k * 0.21) % 1.0
            d.ellipse([610 + k * 48 - 32, 580 - su * 170, 610 + k * 48 + 32, 580 - su * 170 + 60], outline=(248, 252, 255, int(210 * (1 - su))), width=5)
        knock = math.sin(t * 20.0) * 14
        draw_puppet(canvas, heads, x=300, foot_y=1610, scale=0.98, outfit="india_plain", head_key="mate_pony", l_arm=(102, 4), r_arm=(-18 + knock, -55))

    # ---- S16: 5 Minutes Before -> NO. 3 Placard ----
    elif shot == 16:
        draw_locker_room_bg(canvas, d, hanging_jersey=False, bench=False)
        d = ImageDraw.Draw(canvas, "RGBA")
        # Wall clock center-top
        cx, cy = 540, 595
        d.ellipse([cx - 88, cy - 88, cx + 88, cy + 88], fill=(250, 248, 242), outline=INK, width=6)
        for k in range(12):
            a = k * math.pi / 6
            d.line([(cx + math.cos(a) * 66, cy + math.sin(a) * 66), (cx + math.cos(a) * 76, cy + math.sin(a) * 76)], fill=INK, width=4)
        ma = -math.pi / 2 + t * 1.4
        d.line([(cx, cy), (cx + math.cos(ma) * 62, cy + math.sin(ma) * 62)], fill=ACTIVE_RED, width=6)
        d.line([(cx, cy), (cx - 28, cy + 28)], fill=INK, width=7)
        draw_puppet(canvas, heads, x=285, foot_y=1610, scale=0.96, outfit="coach_blue", head_key="coach", l_arm=(102, 6), r_arm=(10, -18))
        draw_puppet(
            canvas, heads, x=755, foot_y=1610, scale=1.0, outfit="india_5",
            head_key="hero_shock", l_arm=(128, -86), r_arm=(52, 86),
            wet_drops=True, t=t, chest_placard=("3" if p > 0.44 else ""),
        )

    # ---- S17: 339 Mountain Stakes (Massive 339 + Shaded Two-Tone Ridges!) ----
    elif shot == 17:
        canvas.paste(make_gradient((146, 78, 142), (232, 148, 68), (218, 118, 148), 0.42), (0, 0))
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_floodlight(d, 108, 430, 960)
        draw_floodlight(d, 972, 430, 960)
        # Shaded two-tone twin mountain silhouettes behind pitch (lit left ridge + shadowed right face!)
        d.polygon([(0, 1210), (310, 560), (310, 1210)], fill=(154, 124, 188), outline=INK, width=4)
        d.polygon([(310, 560), (650, 1210), (310, 1210)], fill=(98, 74, 142), outline=INK, width=4)
        d.polygon([(380, 1210), (760, 580), (760, 1210)], fill=(142, 112, 178), outline=INK, width=4)
        d.polygon([(760, 580), (1080, 1210), (760, 1210)], fill=(86, 62, 132), outline=INK, width=4)
        draw_polka_crowd(d, 980, 1180, seed=17)
        draw_cricket_pitch(d, 1210)
        # Massive bouncing golden 339 sitting right beneath chunky banner!
        sc339 = 1.0 + 0.035 * math.sin(t * 5.0)
        draw_glow_disc(d, 540, 610, 320, (255, 224, 96), max_alpha=68)
        d.text((540, 608), "339", font=get_font(int(365 * sc339)), fill=ARCH_GOLD, anchor="mm", stroke_width=16, stroke_fill=INK)
        draw_puppet(canvas, heads, x=540, foot_y=1675, scale=1.20, outfit="india_5_pads", head_key="hero_sad", l_arm=(132, -84), r_arm=(48, 84), r_prop="bat", r_prop_ang=12, gloves=True, t=t)

    # ---- S18: Woh Tiki Rahi (Golden Bat Swoosh + Glowing Ball Trail!) ----
    elif shot == 18:
        draw_stadium_backdrop(canvas, (38, 46, 108), (98, 94, 146), lights=True, crowd=True, moon=True, seed=18)
        d = ImageDraw.Draw(canvas, "RGBA")
        # Shocked Australian fielder right
        draw_puppet(canvas, heads, x=835, foot_y=1545, scale=0.86, outfit="aus_yellow", head_key="aus_stern", l_arm=(102, 8), r_arm=(78, -8), t=t)
        sw = math.sin(p * math.pi) * 48
        # Curved golden bat-swing motion swoosh arc!
        if 0.18 < p < 0.72:
            d.arc([290, 920, 680, 1290], start=-115, end=-10, fill=(255, 232, 124, 165), width=14)
        draw_puppet(canvas, heads, x=390, foot_y=1615, scale=1.02, outfit="india_5_pads", head_key="hero_smile", l_arm=(35, -35), r_arm=(18 - sw, -18), r_prop="bat", r_prop_ang=62 - sw, gloves=True, t=t)
        # Red cricket ball rocketing past with golden streak trail!
        for tk in range(5):
            uk = max(0.0, p - tk * 0.035)
            bx = 470 + uk * 490
            by = 1140 - math.sin(uk * math.pi) * 210
            if tk > 0:
                rr = max(6, 20 - tk * 3)
                d.ellipse([bx - rr, by - rr, bx + rr, by + rr], fill=(255, 224, 138, 160 - tk * 30))
            else:
                d.ellipse([bx - 22, by - 22, bx + 22, by + 22], fill=(216, 44, 48), outline=INK, width=4)

    # ---- S19: 127* Naabaad! (Golden Glow + Sparkles!) ----
    elif shot == 19:
        draw_stadium_backdrop(canvas, (132, 68, 142), (218, 118, 156), (192, 96, 152), lights=True, crowd=True, moon=True, seed=19)
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_glow_disc(d, 770, 690, 260, (255, 226, 98), max_alpha=90)
        draw_puppet(canvas, heads, x=390, foot_y=1620, scale=1.04, outfit="india_5_pads", head_key="hero_smile", l_arm=(102, 6), r_arm=(-42, -48), r_prop="bat", r_prop_ang=2, gloves=True, t=t)
        pop = ease_out_back(min(1.0, p / 0.24), s=1.7)
        if pop > 0.08:
            d.text((770, 690), "127*", font=get_font(max(12, int(210 * pop))), fill=ARCH_GOLD, anchor="mm", stroke_width=12, stroke_fill=INK)
        if p > 0.30:
            draw_ink_rect(d, [585, 810, 955, 920], fill=YELLOW_STRIP, width=5, radius=8)
            d.text((770, 868), "NAABAAD", font=get_font(68), fill=INK, anchor="mm")
            tw_s = 16 + 7 * math.sin(t * 7.5)
            draw_sparkle(d, 608, 606, tw_s)
            draw_sparkle(d, 938, 622, tw_s * 0.85)
        draw_confetti(d, t)
        draw_dust_motes(d, t, col=(255, 240, 178), max_alpha=120)

    # ---- S20: India Final Mein! ----
    elif shot == 20:
        draw_stadium_backdrop(canvas, (32, 48, 112), (82, 96, 158), lights=True, crowd=True, seed=20)
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_firework(d, 230, 560, t, 0.1, (255, 224, 96))
        draw_firework(d, 850, 520, t, 0.55, (255, 134, 178))
        for mx, hk, sc in ((190, "mate_pony", 0.88), (890, "mate_braid", 0.88), (540, "hero_smile", 1.02)):
            arm_j = math.sin(t * 7.0 + mx) * 12
            draw_puppet(canvas, heads, x=mx, foot_y=1615, scale=sc, outfit=("india_5" if mx == 540 else "india_plain"), head_key=hk, l_arm=(-132 + arm_j, -10), r_arm=(-48 - arm_j, 10))
        draw_confetti(d, t)

    # ---- S21: DELAYED NAME REVEAL — Full-Width Edge-to-Edge Golden Marquee Arch ----
    elif shot == 21:
        canvas.paste(make_gradient((30, 50, 128), (104, 146, 222), (62, 98, 188), 0.55), (0, 0))
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_stars(d, t, alpha=210)
        draw_glow_disc(d, W // 2, 1020, 590, (255, 228, 112), max_alpha=88)
        # Grand FULL-WIDTH 3-ring royal blue & golden marquee rainbow arch!
        acx, acy = W // 2, 1340
        rings = [(640, 1040, (42, 70, 162)), (555, 930, ARCH_GOLD), (465, 820, (54, 92, 186)), (380, 710, ARCH_GOLD), (295, 600, (118, 168, 242))]
        for rw, rh, col in rings:
            d.ellipse([acx - rw, acy - rh, acx + rw, acy + rh], fill=col, outline=INK, width=5)
        # Chasing glowing white bulbs around gold arches
        for rw, rh in ((510, 875), (338, 655)):
            n_b = 22
            for k in range(n_b):
                a = math.pi + k * (math.pi / (n_b - 1))
                bx = acx + math.cos(a) * rw
                by = acy + math.sin(a) * rh
                lit = 0.55 + 0.45 * math.sin(t * 9.0 + k * 0.9)
                rr = 16 if lit > 0.72 else 11
                d.ellipse([bx - rr, by - rr, bx + rr, by + rr], fill=(255, 255, 232))
        # Golden stage floor drawn OVER bottom of arch so it stands cleanly!
        d.rectangle([0, 1615, W, H], fill=(244, 214, 98), outline=INK, width=5)
        # Full-height hero standing proud with raised bat clearly out to the RIGHT of her hair!
        draw_puppet(canvas, heads, x=520, foot_y=1675, scale=1.24, outfit="india_5_pads", head_key="hero_smile", l_arm=(132, -84), r_arm=(-38, -50), r_prop="bat", r_prop_ang=2, gloves=True, t=t)
        # Ornate gold brass nameplate plaque spanning nearly edge-to-edge!
        draw_ink_rect(d, [50, 1178, W - 50, 1326], fill=(244, 198, 66), width=6, radius=18)
        draw_ink_rect(d, [64, 1192, W - 64, 1312], fill=(248, 212, 92), width=3, radius=12)
        d.text((W / 2, 1255), "JEMIMAH RODRIGUES", font=get_font(98), fill=INK, anchor="mm")
        for sx, sy, ph in ((140, 480, 0.0), (940, 500, 1.4), (240, 290, 2.5), (840, 310, 3.8)):
            draw_sparkle(d, sx, sy, 18 + 10 * math.sin(t * 6.5 + ph))
        draw_confetti(d, t)
        draw_dust_motes(d, t, col=(255, 246, 188), max_alpha=125)

    # ---- S22: Father + Daughter Happy Tears Callback ----
    elif shot == 22:
        draw_stadium_backdrop(canvas, (144, 76, 148), (218, 128, 145), (192, 96, 142), lights=True, crowd=True, seed=22)
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_puppet(canvas, heads, x=415, foot_y=1615, scale=1.02, outfit="india_5", head_key="hero_smile", l_arm=(102, 8), r_arm=(78, -8), crying=True, t=t)
        draw_puppet(canvas, heads, x=675, foot_y=1615, scale=1.02, outfit="dad_cream", head_key="dad_old", l_arm=(186, -4), r_arm=(80, -10), crying=True, t=t + 0.3)
        draw_confetti(d, t)

    # ---- S23: World Cup Trophy Celebration ----
    elif shot == 23:
        draw_stadium_backdrop(canvas, (38, 48, 108), (94, 104, 162), lights=True, crowd=True, seed=23)
        d = ImageDraw.Draw(canvas, "RGBA")
        draw_firework(d, 210, 560, t, 0.2, (255, 224, 96))
        draw_firework(d, 870, 560, t, 0.7, (132, 224, 255))
        draw_puppet(canvas, heads, x=195, foot_y=1610, scale=0.88, outfit="india_plain", head_key="mate_pony", l_arm=(-132, -8), r_arm=(-48, 8))
        draw_puppet(canvas, heads, x=885, foot_y=1610, scale=0.88, outfit="india_plain", head_key="mate_braid", l_arm=(-132, -8), r_arm=(-48, 8))
        draw_puppet(canvas, heads, x=540, foot_y=1620, scale=1.06, outfit="india_5", head_key="hero_smile", l_arm=(112, -88), r_arm=(68, 88))
        # Centered golden World Cup trophy held symmetrically in BOTH hands!
        tx, ty, sc_t = 540, 1212, 1.05
        tc = (248, 206, 52)
        d.rounded_rectangle([tx - 56 * sc_t, ty + 28 * sc_t, tx + 56 * sc_t, ty + 56 * sc_t], radius=6, fill=(78, 56, 36), outline=INK, width=4)
        d.polygon([(tx - 24 * sc_t, ty + 28 * sc_t), (tx + 24 * sc_t, ty + 28 * sc_t), (tx + 12 * sc_t, ty - 22 * sc_t), (tx - 12 * sc_t, ty - 22 * sc_t)], fill=tc, outline=INK, width=4)
        d.pieslice([tx - 62 * sc_t, ty - 124 * sc_t, tx + 62 * sc_t, ty + 4 * sc_t], start=0, end=180, fill=tc, outline=INK, width=4)
        d.arc([tx - 88 * sc_t, ty - 98 * sc_t, tx - 32 * sc_t, ty - 28 * sc_t], start=90, end=270, fill=tc, width=10)
        d.arc([tx + 32 * sc_t, ty - 98 * sc_t, tx + 88 * sc_t, ty - 28 * sc_t], start=270, end=90, fill=tc, width=10)
        d.ellipse([tx - 48 * sc_t, ty - 58 * sc_t, tx + 48 * sc_t, ty - 34 * sc_t], fill=(255, 232, 118), outline=INK, width=3)
        draw_confetti(d, t)

    # ---- S24: Night Ocean -> Rich Rose -> Blazing Golden Sunrise Halo ----
    elif shot == 24:
        # Smooth 4-stage cinema blend: deep indigo -> magenta-rose -> fiery amber -> blazing gold!
        k = min(1.0, max(0.0, (p - 0.06) / 0.72))
        sky_a = make_gradient((24, 34, 88), (64, 78, 134))
        sky_b = make_gradient((138, 62, 132), (232, 126, 128))
        sky_c = make_gradient((234, 148, 72), (254, 218, 118))
        sky_d = make_gradient((248, 206, 92), (255, 246, 192))
        if k < 0.34:
            sky = Image.blend(sky_a, sky_b, k / 0.34)
        elif k < 0.68:
            sky = Image.blend(sky_b, sky_c, (k - 0.34) / 0.34)
        else:
            sky = Image.blend(sky_c, sky_d, (k - 0.68) / 0.32)
        canvas.paste(sky, (0, 0))
        d = ImageDraw.Draw(canvas, "RGBA")
        if k < 0.55:
            draw_stars(d, t, alpha=int(210 * (1.0 - k / 0.55)))
        # Blazing golden sun halo rising directly behind head!
        sun_y = 1200 - k * 410
        draw_glow_disc(d, 540, sun_y, 390, (255, 216, 86), max_alpha=int(65 + 115 * k))
        d.ellipse([330, sun_y - 210, 750, sun_y + 210], fill=(255, 238, 108, int(90 + 165 * k)))
        # Ocean waves (organic curved hand-painted wave arcs + golden shimmer path!)
        sea_col = (int(34 + 34 * k), int(76 + 98 * k), int(146 + 68 * k))
        d.rectangle([0, 1180, W, 1490], fill=sea_col, outline=INK, width=4)
        for wy in (1222, 1280, 1338, 1396, 1450):
            ox = math.sin(t * 2.2 + wy * 0.05) * 24
            for wx in range(-20, W + 40, 180):
                d.arc([wx + ox, wy - 14, wx + 150 + ox, wy + 22], start=195, end=345, fill=(238, 246, 252, 155), width=4)
            rw = 52 + (wy - 1180) * 0.50
            d.arc([540 - rw + ox * 0.4, wy - 10, 540 + rw + ox * 0.4, wy + 18], start=190, end=350, fill=(255, 236, 138, int(85 + 155 * k)), width=7)
        # Wooden pier foreground with warm painted wood-grain streaks
        d.rectangle([0, 1490, W, H], fill=(168, 128, 92), outline=INK, width=4)
        for px in range(0, W, 135):
            d.line([(px, 1490), (px - 60, H)], fill=(116, 84, 54), width=5)
            d.line([(px + 42, 1496), (px - 8, H)], fill=(142, 106, 72, 110), width=3)
            d.line([(px + 84, 1502), (px + 28, H)], fill=(192, 154, 116, 85), width=2)
        # Arms open wide joyfully as sunrise arrives (full natural height!)
        l_ang = 112 + k * 64
        r_ang = 68 - k * 64
        draw_puppet(canvas, heads, x=540, foot_y=1675, scale=1.22, outfit="india_5", head_key=("hero_smile" if k > 0.35 else "hero_sad"), l_arm=(l_ang, 0), r_arm=(r_ang, 0), t=t)
        draw_dust_motes(d, t, col=(255, 246, 186), max_alpha=int(60 + 95 * k), speed_mul=0.85)

    return canvas


def render_frame_full(sc: dict, t: float, heads: dict[str, Image.Image]) -> Image.Image:
    fr = render_stage(sc["shot"], t, sc["dur"], heads)
    # Apply buttery cinema camera drift BEFORE paper emboss & crisp UI overlays!
    fr = apply_cinema_drift(fr, t, sc["dur"], mode=DRIFT_MODE.get(sc["shot"], "push"), focus_y=0.45)
    # Apply global directional cold-pressed watercolor paper texture across scene art
    fr = apply_paper_emboss(fr)
    # Exact @shreyesbagall yellow top strip (hidden on quiet poetic S24 sunrise closure!) + white torn caption strip
    sc_ov = dict(sc, top_strip="", top_strip_2="") if sc["shot"] == 24 else sc
    fr = apply_overlays(fr, sc_ov, t, sc["dur"])
    return fr


def render_scene_worker(task: dict) -> str:
    idx = task["idx"]
    sc = task["sc"]
    prev_sc = task["prev_sc"]
    n_frames = task["n_frames"]
    prev_n = task["prev_n"]

    heads = load_head_bank(RAW_HEADS)
    prev_last = None
    if idx > 0 and prev_sc is not None:
        prev_last = render_frame_full(prev_sc, (prev_n - 1) / FPS, heads)

    out_clip = CLIPS_DIR / f"seg_{idx:02d}.mp4"
    ff = subprocess.Popen(
        [
            "ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
            "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
            "-vf", "cas=0.28",
            "-c:v", "libx264", "-preset", "medium", "-crf", "15",
            "-maxrate", "10000k", "-bufsize", "20000k",
            "-pix_fmt", "yuv420p", "-profile:v", "high", "-level", "4.1", str(out_clip),
        ],
        stdin=subprocess.PIPE,
    )
    wipe_dir = sc.get("wipe_in", "h_rl")
    for f in range(n_frames):
        t = f / FPS
        fr = render_frame_full(sc, t, heads)
        if idx > 0 and f < TR_FRAMES and prev_last is not None:
            p_w = (f + 1) / (TR_FRAMES + 1)
            fr = xerox_torn_wipe(prev_last, fr, p_w, wipe_dir, seed=idx)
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

    # Force fresh head extraction on main process once so workers load clean cached PNGs
    cut_dir = WORK_DIR / "heads_cut"
    if cut_dir.exists():
        for f in cut_dir.glob("*.png"):
            f.unlink()
    heads = load_head_bank(RAW_HEADS)
    print(f"[HEADS] Extracted {len(heads)} sprites: {sorted(heads.keys())}")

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
    print(f"[RENDER] Rendering {len(scenes)} animated scenes ({sum(frame_counts)} frames, {sum(frame_counts)/FPS:.2f}s) on {workers} cores...")
    with ProcessPoolExecutor(max_workers=workers) as ex:
        seg_files = list(ex.map(render_scene_worker, tasks))

    concat_txt = CLIPS_DIR / "concat.txt"
    concat_txt.write_text("\n".join(f"file '{sf}'" for sf in seg_files) + "\n", encoding="utf-8")

    total_dur = sum(frame_counts) / float(FPS)
    wipe_times = [sf / float(FPS) for sf in start_frames[1:]]
    pivot_s = start_frames[12] / float(FPS)
    reveal_s = start_frames[20] / float(FPS)
    master_wav = WORK_DIR / "voice_with_bgm_master_v2.wav"
    if not master_wav.exists():
        sfx_events = {
            "heartbeat": [
                start_frames[9] / float(FPS) + 0.12,
                start_frames[9] / float(FPS) + 0.85,
                start_frames[15] / float(FPS) + 0.35,
                start_frames[15] / float(FPS) + 1.35,
                start_frames[15] / float(FPS) + 2.35,
            ],
            "bat_crack": [start_frames[17] / float(FPS) + 0.65],
            "reveal_chime": [start_frames[20] / float(FPS) + 0.08],
        }
        print("[AUDIO] Synthesizing warm acoustic ballad BGM + story SFX & mastering to -14.1 LUFS...")
        mix_xerox_audio(WORK_DIR / "voice_track.wav", total_dur, master_wav, wipe_times=wipe_times, pivot_s=pivot_s, reveal_s=reveal_s, sfx_events=sfx_events)
    else:
        print(f"[AUDIO] Reusing verified master audio: {master_wav.name}")

    subprocess.run(
        [
            "ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(concat_txt),
            "-i", str(master_wav),
            "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", str(OUT_MP4),
        ],
        check=True,
    )
    print(f"[DONE] Rendered {OUT_MP4} ({OUT_MP4.stat().st_size/1e6:.2f} MB, {total_dur:.2f}s) in {time.time() - t0:.1f}s")

    # Save exact 12-panel contact sheets + key full-res frames for visual QA!
    qa_frames_dir = WORK_DIR / "qa_frames_v3"
    qa_frames_dir.mkdir(exist_ok=True)
    sheet_items = []
    for i, sc in enumerate(scenes):
        mid_t = sc["dur"] * 0.56
        im = render_frame_full(sc, mid_t, heads)
        im.save(qa_frames_dir / f"s{sc['shot']:02d}.png")
        st_s = start_frames[i] / float(FPS)
        sheet_items.append((f"S{sc['shot']:02d} {st_s:.1f}-{st_s+sc['dur']:.1f}s", im))
    make_contact_sheet(sheet_items[:12], WORK_DIR / "our_contact_sheet_v3_1.png", cols=4)
    make_contact_sheet(sheet_items[12:], WORK_DIR / "our_contact_sheet_v3_2.png", cols=4)
    print("[QA] Saved our_contact_sheet_v3_1.png, our_contact_sheet_v3_2.png, and qa_frames_v3/s01..s24.png")
    return 0


if __name__ == "__main__":
    sys.exit(main())
