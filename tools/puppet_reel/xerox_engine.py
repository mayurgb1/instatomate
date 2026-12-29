"""1:1 @shreyesbagall Paper-Cut Code Animation Engine (`xerox_engine.py`).

Implements exact visual specs from SHREYESBAGALL_XEROX_BLUEPRINT.md:
  - Border-seeded flood-fill alpha cutout for 2x2 caricature head sheets (preserves white sclera & teeth!)
  - 1.5x supersampled hand-inked vector drawer (`#130F0B` ink outlines, zero brass rivets!)
  - Global directional cold-pressed watercolor paper emboss bump texture
  - Articulated 2D `PaperPuppet` rig with dynamic arms, props, outfits & animated cyan teardrops
  - Exact yellow torn top banner (`#F3D320`, Y=16.1%, tilted -1.6°, NO pin, mid-shot swap support)
  - Exact warm-white torn bottom caption strip (`#F7F5EF`, Y=76.0%, `#130F0B` ink, `#E23F26` red active word)
  - Exclusive 12-frame (0.40s) jagged white fibrous torn-paper wipes (`h_rl` & `v_bt`)
  - Karplus-Strong plucked acoustic guitar + pad + soaring climax flute/violin BGM (~8.2 dB below voice, -14.1 LUFS)
"""
from __future__ import annotations

import math
import random
import subprocess
import wave
from collections import deque
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = Path(__file__).resolve().parent
FONT_PATH = str(HERE / "BebasNeue.ttf")

W, H, FPS = 1080, 1920, 30
TR_FRAMES = 12  # 0.40s jagged fibrous torn-paper wipe

# Exact pixel-verified @shreyesbagall #HEX palette
INK = (19, 15, 11)             # #130F0B
YELLOW_STRIP = (243, 211, 32)  # #F3D320
WHITE_STRIP = (247, 245, 239)  # #F7F5EF
TEAR_WHITE = (248, 248, 241)   # #F8F8F1
ACTIVE_RED = (226, 63, 38)     # #E23F26
INDIA_BLUE = (53, 108, 249)    # #356CF9
INDIA_ORANGE = (245, 152, 42)
SKIN_TAN = (214, 150, 97)      # #D69661
TEAR_CYAN = (123, 213, 245)    # #7BD5F5
ARCH_GOLD = (252, 232, 62)     # #FCE83E
CREAM_PAD = (248, 245, 238)
GRASS_GREEN = (98, 184, 96)
PITCH_TAN = (232, 224, 168)

_FONT_CACHE: dict[int, ImageFont.FreeTypeFont] = {}


def get_font(sz: int) -> ImageFont.FreeTypeFont:
    sz_i = max(1, int(sz))
    f = _FONT_CACHE.get(sz_i)
    if f is None:
        f = ImageFont.truetype(FONT_PATH, sz_i)
        _FONT_CACHE[sz_i] = f
    return f


# ---------------------------------------------------------------------------
# 1. Global cold-pressed watercolor paper emboss bump texture (cached once)
# ---------------------------------------------------------------------------
def _build_paper_grain() -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(2025)
    # Rich multi-scale cotton paper fiber heightmap matching @shreyesbagall's warm tactile look
    fine = rng.normal(0.0, 1.0, (H, W)).astype(np.float32)
    med = np.asarray(
        Image.fromarray(np.clip(128 + rng.normal(0, 48, (H // 3, W // 3)), 0, 255).astype(np.uint8)).resize((W, H), Image.BILINEAR),
        dtype=np.float32,
    ) / 128.0 - 1.0
    coarse = np.asarray(
        Image.fromarray(np.clip(128 + rng.normal(0, 42, (H // 11, W // 11)), 0, 255).astype(np.uint8)).resize((W, H), Image.BILINEAR),
        dtype=np.float32,
    ) / 128.0 - 1.0
    hmap = 0.28 * fine + 0.44 * med + 0.28 * coarse
    # Directional 45-degree emboss gradient (stronger visible paper tooth!)
    gx = np.zeros_like(hmap)
    gy = np.zeros_like(hmap)
    gx[:, 1:-1] = hmap[:, 2:] - hmap[:, :-2]
    gy[1:-1, :] = hmap[2:, :] - hmap[:-2, :]
    emboss = np.clip((gx * 0.65 + gy * 0.65) * 9.5 + hmap * 3.8, -20.0, 20.0)
    # Warm analog edge vignette
    yy = np.linspace(-1.0, 1.0, H, dtype=np.float32)[:, None]
    xx = np.linspace(-1.0, 1.0, W, dtype=np.float32)[None, :]
    vig = (1.0 - 0.085 * np.clip((xx * xx * 0.85 + yy * yy * 0.65) ** 1.35, 0.0, 1.0))
    return emboss[..., None].astype(np.float32), vig[..., None].astype(np.float32)


_PAPER_EMBOSS, _PAPER_VIG = _build_paper_grain()
_WARM_WASH = np.array([238.0, 224.0, 198.0], dtype=np.float32)[None, None, :]


def apply_paper_emboss(rgb_img: Image.Image) -> Image.Image:
    arr = np.asarray(rgb_img, dtype=np.float32)
    # Subtle 5% warm analog watercolor wash unifies painted AI heads with drawn bodies & backgrounds!
    warm = arr * 0.945 + _WARM_WASH * 0.055
    out = warm * _PAPER_VIG + _PAPER_EMBOSS
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8))


# ---------------------------------------------------------------------------
# 2. Border-seeded flood-fill cutout for 2x2 caricature head sprite sheets
# ---------------------------------------------------------------------------
def _flood_cutout_white(crop_rgb: Image.Image, target_h: int = 340) -> Image.Image:
    arr = np.asarray(crop_rgb.convert("RGB"))
    h, w, _ = arr.shape
    mn = arr.min(axis=2)
    mx = arr.max(axis=2)
    # Pixels eligible as outer white paper background
    is_bg_cand = (mn >= 218) & ((mx - mn) <= 32)
    visited = np.zeros((h, w), dtype=bool)
    q = deque()
    for x in range(w):
        if is_bg_cand[0, x]:
            visited[0, x] = True; q.append((0, x))
        if is_bg_cand[h - 1, x]:
            visited[h - 1, x] = True; q.append((h - 1, x))
    for y in range(h):
        if is_bg_cand[y, 0] and not visited[y, 0]:
            visited[y, 0] = True; q.append((y, 0))
        if is_bg_cand[y, w - 1] and not visited[y, w - 1]:
            visited[y, w - 1] = True; q.append((y, w - 1))

    # Fast 4-connected BFS from border ONLY -> eye whites & teeth remain 100% solid!
    while q:
        cy, cx = q.popleft()
        if cy > 0 and not visited[cy - 1, cx] and is_bg_cand[cy - 1, cx]:
            visited[cy - 1, cx] = True; q.append((cy - 1, cx))
        if cy + 1 < h and not visited[cy + 1, cx] and is_bg_cand[cy + 1, cx]:
            visited[cy + 1, cx] = True; q.append((cy + 1, cx))
        if cx > 0 and not visited[cy, cx - 1] and is_bg_cand[cy, cx - 1]:
            visited[cy, cx - 1] = True; q.append((cy, cx - 1))
        if cx + 1 < w and not visited[cy, cx + 1] and is_bg_cand[cy, cx + 1]:
            visited[cy, cx + 1] = True; q.append((cy, cx + 1))

    # Also clear any trapped pure-white hair-loop pockets outside the inner face zone
    # (preserves white eye sclera & teeth inside |x-cx|<=0.26*w and y<=0.74*h!)
    yy, xx = np.mgrid[0:h, 0:w]
    outside_face = (np.abs(xx - w * 0.5) > w * 0.27) | (yy > h * 0.76) | (yy < h * 0.14)
    pure_white = (mn >= 240) & ((mx - mn) <= 18)
    visited = visited | (pure_white & outside_face)

    alpha = np.where(visited, 0, 255).astype(np.uint8)
    # Trim 1px outer light halo inside the silhouette edge (defringe on dark skies)
    a_im = Image.fromarray(alpha)
    a_erode = a_im.filter(ImageFilter.MinFilter(3))
    a_soft = a_erode.filter(ImageFilter.GaussianBlur(0.8))
    # Crop tightly to non-transparent bounding box
    bbox = a_im.getbbox()
    if bbox is None:
        return Image.new("RGBA", (target_h, target_h), (0, 0, 0, 0))
    pad = 8
    x0 = max(0, bbox[0] - pad)
    y0 = max(0, bbox[1] - pad)
    x1 = min(w, bbox[2] + pad)
    y1 = min(h, bbox[3] + pad)
    rgba = np.dstack([arr[y0:y1, x0:x1], np.asarray(a_soft)[y0:y1, x0:x1]])
    # Slightly darken anti-aliased fringe pixels near transparent edge so zero white glow leaks
    edge = (rgba[:, :, 3] > 0) & (rgba[:, :, 3] < 220)
    rgb_f = rgba[:, :, :3].astype(np.float32)
    bright_fringe = edge & (rgb_f.min(axis=2) > 150)
    rgb_f[bright_fringe] *= 0.25
    rgba[:, :, :3] = np.clip(rgb_f, 0, 255).astype(np.uint8)
    out = Image.fromarray(rgba, "RGBA")
    sc = target_h / max(1, out.height)
    return out.resize((max(1, int(round(out.width * sc))), target_h), Image.LANCZOS)


def slice_2x2_heads(sheet_path: Path, keys: tuple[str, str, str, str], target_h: int = 360) -> dict[str, Image.Image]:
    im = Image.open(sheet_path).convert("RGB")
    gw, gh = im.size
    arr = np.asarray(im, dtype=np.float32)
    # Locate whitest gutter rows/cols in 38%..62% middle band
    x0, x1 = int(gw * 0.38), int(gw * 0.62)
    col_dark = (255.0 - arr[int(gh * 0.08):int(gh * 0.92), x0:x1]).mean(axis=(0, 2))
    mid_x = x0 + int(np.argmin(col_dark))
    y0, y1 = int(gh * 0.38), int(gh * 0.62)
    row_dark = (255.0 - arr[y0:y1, int(gw * 0.08):int(gw * 0.92)]).mean(axis=(1, 2))
    mid_y = y0 + int(np.argmin(row_dark))
    quads = [
        (0, 0, mid_x, mid_y),
        (mid_x, 0, gw, mid_y),
        (0, mid_y, mid_x, gh),
        (mid_x, mid_y, gw, gh),
    ]
    out: dict[str, Image.Image] = {}
    for k, box in zip(keys, quads):
        out[k] = _flood_cutout_white(im.crop(box), target_h=target_h)
    return out


def make_procedural_head(kind: str, target_h: int = 340) -> Image.Image:
    """Warm shaded editorial fallback head with cheek blush, hair strands & expressive eyes."""
    cw, ch = 300, 340
    im = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    skin = (214, 152, 102, 255)
    skin_sh = (192, 126, 80, 255)
    hair = (44, 30, 24, 255)
    hair_hi = (78, 56, 44, 255)
    # Ears
    d.ellipse([48, 152, 88, 208], fill=skin_sh, outline=INK + (255,), width=6)
    d.ellipse([212, 152, 252, 208], fill=skin_sh, outline=INK + (255,), width=6)
    # Soft face oval + subtle jawline shade (proper opaque warm tones — ZERO alpha-overwrite bruises!)
    d.ellipse([66, 68, 234, 286], fill=skin, outline=INK + (255,), width=6)
    d.pieslice([76, 178, 224, 282], start=18, end=162, fill=(198, 134, 86, 255))
    # Subtle warm rosy cheek blush (blended onto skin color directly, never raw alpha overwrite!)
    d.ellipse([84, 192, 120, 212], fill=(224, 146, 114, 255))
    d.ellipse([180, 192, 216, 212], fill=(224, 146, 114, 255))
    # Layered boy hair with warm highlight swoosh
    d.pieslice([58, 46, 242, 200], start=172, end=368, fill=hair, outline=INK + (255,), width=6)
    d.ellipse([72, 54, 186, 112], fill=hair_hi)
    d.pieslice([68, 92, 234, 168], start=192, end=348, fill=hair)
    d.arc([84, 72, 168, 126], start=195, end=315, fill=(116, 86, 68, 255), width=5)
    # Expressive almond eyes (white sclera + warm brown iris + double catchlight + lash)
    for idx_e, ex in enumerate((115, 185)):
        d.ellipse([ex - 20, 146, ex + 20, 175], fill=(252, 250, 248, 255), outline=INK + (255,), width=4)
        d.ellipse([ex - 11, 148, ex + 11, 172], fill=(64, 40, 24, 255))
        d.ellipse([ex - 5, 154, ex + 5, 165], fill=(18, 12, 10, 255))
        d.ellipse([ex - 6, 150, ex + 1, 157], fill=(255, 255, 255, 255))
        d.ellipse([ex + 3, 162, ex + 7, 166], fill=(255, 255, 255, 210))
        brow_tilt = (-6 if idx_e == 0 else 6) if kind == "bro_stern" else 0
        d.line([(ex - 22, 134 - brow_tilt), (ex + 22, 134 + brow_tilt)], fill=INK + (255,), width=7, joint="curve")
    # Nose bridge & warm shadow
    d.line([(150, 168), (146, 200), (156, 206)], fill=(154, 96, 60, 190), width=4, joint="curve")
    # Mouth
    if kind == "bro_smile":
        d.pieslice([114, 214, 186, 258], start=0, end=180, fill=(252, 250, 248, 255), outline=INK + (255,), width=5)
        d.arc([114, 224, 186, 258], start=10, end=170, fill=(226, 118, 108, 190), width=8)
    else:
        d.arc([118, 226, 182, 256], start=192, end=348, fill=INK + (255,), width=6)
    sc = target_h / ch
    return im.resize((int(cw * sc), target_h), Image.LANCZOS)


def load_head_bank(raw_dir: Path) -> dict[str, Image.Image]:
    """Load extracted PNG/RGBA head sprites if present, saving cached PNGs for instant worker load."""
    cache_dir = raw_dir.parent / "heads_cut"
    cache_dir.mkdir(parents=True, exist_ok=True)
    bank: dict[str, Image.Image] = {}
    sheets = [
        (raw_dir / "hero_adult_2x2.png", ("hero_smile", "hero_sad", "hero_cry", "hero_shock")),
        (raw_dir / "family_2x2.png", ("child_smile", "dad_young", "dad_old", "mom_concern")),
        (raw_dir / "cast_2x2.png", ("coach", "mate_pony", "mate_braid", "aus_stern")),
    ]
    for path, keys in sheets:
        if all((cache_dir / f"{k}.png").exists() for k in keys):
            for k in keys:
                bank[k] = Image.open(cache_dir / f"{k}.png").convert("RGBA")
        elif path.exists():
            cut = slice_2x2_heads(path, keys, target_h=360)
            for k, im in cut.items():
                im.save(cache_dir / f"{k}.png")
                bank[k] = im
    # Minor characters (childhood brothers in S02)
    bank["bro_smile"] = make_procedural_head("bro_smile")
    bank["bro_stern"] = make_procedural_head("bro_stern")
    return bank


# ---------------------------------------------------------------------------
# 3. Hand-inked vector drawing helpers (thin #130F0B outlines, zero brass pins)
# ---------------------------------------------------------------------------
def wobble_line(d: ImageDraw.ImageDraw, p0: tuple[float, float], p1: tuple[float, float],
                color=INK, width: int = 4, amp: float = 1.2, seed: int = 1):
    x0, y0 = p0; x1, y1 = p1
    dist = math.hypot(x1 - x0, y1 - y0)
    steps = max(2, int(dist / 26))
    nx, ny = -(y1 - y0) / max(dist, 1e-4), (x1 - x0) / max(dist, 1e-4)
    pts = []
    for i in range(steps + 1):
        u = i / steps
        jitter = math.sin(u * 9.3 + seed * 1.7) * amp if 0 < i < steps else 0.0
        pts.append((x0 + (x1 - x0) * u + nx * jitter, y0 + (y1 - y0) * u + ny * jitter))
    d.line(pts, fill=color, width=width, joint="curve")


def draw_ink_rect(d: ImageDraw.ImageDraw, box, fill, outline=INK, width: int = 4, radius: int = 0):
    if radius > 0:
        d.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=width)
    else:
        d.rectangle(box, fill=fill, outline=outline, width=width)


def draw_limb_capsule(d: ImageDraw.ImageDraw, p0, p1, thickness: float, fill, outline=INK, width: int = 4):
    """Draw a clean rounded paper-cut limb segment with #130F0B outer stroke & inner color fill."""
    x0, y0 = p0; x1, y1 = p1
    r_out = thickness / 2.0 + width
    r_in = thickness / 2.0
    ang = math.atan2(y1 - y0, x1 - x0)
    nx, ny = -math.sin(ang), math.cos(ang)
    # Outer ink contour
    poly_o = [
        (x0 + nx * r_out, y0 + ny * r_out), (x1 + nx * r_out, y1 + ny * r_out),
        (x1 - nx * r_out, y1 - ny * r_out), (x0 - nx * r_out, y0 - ny * r_out),
    ]
    d.polygon(poly_o, fill=outline)
    d.ellipse([x0 - r_out, y0 - r_out, x0 + r_out, y0 + r_out], fill=outline)
    d.ellipse([x1 - r_out, y1 - r_out, x1 + r_out, y1 + r_out], fill=outline)
    # Inner fill
    poly_i = [
        (x0 + nx * r_in, y0 + ny * r_in), (x1 + nx * r_in, y1 + ny * r_in),
        (x1 - nx * r_in, y1 - ny * r_in), (x0 - nx * r_in, y0 - ny * r_in),
    ]
    d.polygon(poly_i, fill=fill)
    d.ellipse([x0 - r_in, y0 - r_in, x0 + r_in, y0 + r_in], fill=fill)
    d.ellipse([x1 - r_in, y1 - r_in, x1 + r_in, y1 + r_in], fill=fill)


def paste_rotated(canvas: Image.Image, sprite: Image.Image, cx: float, cy: float, angle_deg: float = 0.0, scale: float = 1.0):
    im = sprite
    if abs(scale - 1.0) > 0.01:
        im = im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))), Image.LANCZOS)
    if abs(angle_deg) > 0.2:
        im = im.rotate(angle_deg, resample=Image.BICUBIC, expand=True)
    canvas.paste(im, (int(cx - im.width / 2), int(cy - im.height / 2)), im)


# ---------------------------------------------------------------------------
# 4. Easing, Camera Drift, Atmosphere, Glows, Sparkles & Floodlight Cones
# ---------------------------------------------------------------------------
def ease_out_cubic(u: float) -> float:
    u = max(0.0, min(1.0, u))
    return 1.0 - (1.0 - u) ** 3


def ease_out_back(u: float, s: float = 1.65) -> float:
    u = max(0.0, min(1.0, u)) - 1.0
    return 1.0 + (s + 1.0) * u * u * u + s * u * u


def apply_cinema_drift(img: Image.Image, t: float, dur: float, mode: str = "push", focus_y: float = 0.46) -> Image.Image:
    """Buttery smooth cinema push-in / pull-back camera drift (single LANCZOS pass, razor-sharp!)."""
    p = ease_out_cubic(t / max(0.05, dur))
    if mode == "pull":
        z = 1.052 - 0.052 * p
    elif mode == "push_deep":
        z = 1.0 + 0.068 * p
    elif mode == "static":
        return img
    else:
        z = 1.0 + 0.044 * p
    if abs(z - 1.0) < 0.001:
        return img
    cw, ch = W / z, H / z
    cx = W / 2.0
    cy = max(ch / 2.0, min(H - ch / 2.0, H * focus_y))
    return img.resize((W, H), Image.LANCZOS, box=(cx - cw / 2.0, cy - ch / 2.0, cx + cw / 2.0, cy + ch / 2.0))


def draw_glow_disc(d: ImageDraw.ImageDraw, cx: float, cy: float, radius: float, rgb: tuple[int, int, int], max_alpha: int = 90, rings: int = 6):
    """Layered soft atmospheric radial glow (pure alpha discs, super fast & crisp)."""
    for k in range(rings, 0, -1):
        u = k / rings
        r = radius * u
        a = int(max_alpha * ((1.0 - u * 0.78) ** 1.6) / (rings * 0.38))
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=rgb + (min(255, max(1, a)),))


def draw_spotlight_cone(d: ImageDraw.ImageDraw, x_top: float, y_top: float, x_bot: float, y_bot: float, spread_top: float, spread_bot: float, rgb=(255, 246, 200), alpha: int = 24):
    """Volumetric glowing stadium floodlight / overhead lamp beam cone."""
    for s, mul in ((1.0, 0.55), (0.68, 0.80), (0.40, 1.0)):
        st = spread_top * s
        sb = spread_bot * s
        d.polygon([(x_top - st, y_top), (x_top + st, y_top), (x_bot + sb, y_bot), (x_bot - sb, y_bot)],
                  fill=rgb + (int(alpha * mul),))


def draw_sparkle(d: ImageDraw.ImageDraw, cx: float, cy: float, size: float, col=(255, 250, 210, 235)):
    """Crisp 4-point editorial twinkle star."""
    s = size
    q = size * 0.24
    pts = [(cx, cy - s), (cx + q, cy - q), (cx + s, cy), (cx + q, cy + q),
           (cx, cy + s), (cx - q, cy + q), (cx - s, cy), (cx - q, cy - q)]
    d.polygon(pts, fill=col)


_MOTES_RND = random.Random(777)
_MOTES = [(_MOTES_RND.uniform(25, W - 25), _MOTES_RND.uniform(80, H - 180), _MOTES_RND.uniform(12, 32), _MOTES_RND.uniform(3, 7), _MOTES_RND.uniform(0, 6.28)) for _ in range(28)]


def draw_dust_motes(d: ImageDraw.ImageDraw, t: float, col=(255, 248, 214), max_alpha: int = 125, speed_mul: float = 1.0):
    """Soft drifting atmospheric sunlit dust / golden bokeh motes for living cinema vibe."""
    for mx, my, spd, mr, ph in _MOTES:
        yy = (my - t * spd * speed_mul) % (H - 220) + 80
        xx = mx + math.sin(t * 0.85 + ph) * 26
        a = int(max_alpha * (0.45 + 0.55 * math.sin(t * 1.9 + ph)))
        d.ellipse([xx - mr, yy - mr, xx + mr, yy + mr], fill=col + (a,))


def draw_mood_vignette(canvas: Image.Image, strength: float = 0.22, tint=(18, 16, 36)):
    """Fast subtle radial mood vignette focusing eye straight onto foreground puppet."""
    yy = np.linspace(-1.0, 1.0, H, dtype=np.float32)[:, None]
    xx = np.linspace(-1.0, 1.0, W, dtype=np.float32)[None, :]
    r = np.clip((xx * xx * 0.9 + yy * yy * 0.65) ** 1.35, 0.0, 1.0)
    mask = (r * strength)[..., None]
    arr = np.asarray(canvas, dtype=np.float32)
    t_arr = np.array(tint, dtype=np.float32)[None, None, :]
    out = arr * (1.0 - mask) + t_arr * mask
    canvas.paste(Image.fromarray(np.clip(out, 0, 255).astype(np.uint8)), (0, 0))


def make_gradient(top_rgb, bot_rgb, mid_rgb=None, mid_pos: float = 0.52) -> Image.Image:
    y = np.linspace(0.0, 1.0, H, dtype=np.float32)[:, None]
    t = np.array(top_rgb, dtype=np.float32)[None, None, :]
    b = np.array(bot_rgb, dtype=np.float32)[None, None, :]
    if mid_rgb is None:
        col = t * (1.0 - y[:, :, None]) + b * y[:, :, None]
    else:
        m = np.array(mid_rgb, dtype=np.float32)[None, None, :]
        u1 = np.clip(y / max(0.01, mid_pos), 0.0, 1.0)[:, :, None]
        u2 = np.clip((y - mid_pos) / max(0.01, 1.0 - mid_pos), 0.0, 1.0)[:, :, None]
        top_half = t * (1.0 - u1) + m * u1
        bot_half = m * (1.0 - u2) + b * u2
        col = np.where((y <= mid_pos)[:, :, None], top_half, bot_half)
    arr = np.broadcast_to(col, (H, W, 3)).astype(np.uint8).copy()
    return Image.fromarray(arr, "RGB")


def draw_paper_cloud(d: ImageDraw.ImageDraw, cx: float, cy: float, sc: float = 1.0, fill=(250, 248, 242)):
    for ox, oy, rw, rh in [(-78, 10, 56, 36), (-36, -14, 62, 46), (18, -22, 68, 52), (68, 4, 54, 38)]:
        d.ellipse([cx + (ox - rw) * sc, cy + (oy - rh) * sc, cx + (ox + rw) * sc, cy + (oy + rh) * sc], fill=fill)
    # Soft bottom outline
    d.arc([cx - 134 * sc, cy - 28 * sc, cx + 122 * sc, cy + 48 * sc], start=10, end=170, fill=(195, 195, 188), width=2)


def draw_polka_crowd(d: ImageDraw.ImageDraw, y_top: int, y_bot: int, seed: int = 7):
    """Exact @shreyesbagall colorful flat polka-dot bokeh crowd tiers!"""
    rnd = random.Random(seed)
    d.rectangle([0, y_top, W, y_bot], fill=(224, 224, 232))
    palette = [
        (53, 108, 249), (245, 148, 42), (246, 206, 54), (248, 246, 242),
        (228, 72, 66), (78, 188, 134), (168, 114, 212),
    ]
    step_y = 26
    for row_i, y in enumerate(range(y_top + 14, y_bot - 12, step_y)):
        # Subtle bench line
        d.line([(0, y + 12), (W, y + 12)], fill=(196, 198, 212), width=2)
        ox = 12 if row_i % 2 else 0
        for x in range(ox, W + 20, 26):
            if rnd.random() < 0.08:
                continue
            c = rnd.choice(palette)
            r = rnd.randint(8, 11)
            d.ellipse([x - r, y - r, x + r, y + r], fill=c)
    # Boundary ribbon below crowd
    ribbon_cols = [(232, 68, 56), (246, 206, 54), (53, 108, 249), (248, 246, 242)]
    rw = W // 12
    for k in range(12):
        d.rectangle([k * rw, y_bot, (k + 1) * rw, y_bot + 30], fill=ribbon_cols[k % 4], outline=INK, width=2)


def draw_floodlight(d: ImageDraw.ImageDraw, cx: float, top_y: float, pole_bot_y: float):
    # Tall pole
    d.rectangle([cx - 8, top_y + 72, cx + 8, pole_bot_y], fill=(90, 96, 112), outline=INK, width=3)
    # Light rack
    d.rounded_rectangle([cx - 58, top_y, cx + 58, top_y + 76], radius=8, fill=(58, 62, 76), outline=INK, width=3)
    for ry in (18, 42, 60):
        for rx in (-40, -20, 0, 20, 40):
            d.ellipse([cx + rx - 6, top_y + ry - 6, cx + rx + 6, top_y + ry + 6], fill=(255, 250, 210))


def draw_cricket_pitch(d: ImageDraw.ImageDraw, y_horizon: int, ground_col=GRASS_GREEN, pitch_col=PITCH_TAN):
    d.rectangle([0, y_horizon, W, H], fill=ground_col)
    # Soft darker stripe
    d.rectangle([0, y_horizon, W, y_horizon + 54], fill=tuple(max(0, c - 14) for c in ground_col))
    # Trapezoid pitch
    d.polygon([(310, y_horizon + 110), (770, y_horizon + 110), (960, H), (120, H)], fill=pitch_col, outline=INK, width=3)
    # Popping creases
    d.line([(240, y_horizon + 160), (840, y_horizon + 160)], fill=(250, 248, 242), width=5)
    d.line([(165, int(H * 0.85)), (915, int(H * 0.85))], fill=(250, 248, 242), width=6)


def draw_teardrops(d: ImageDraw.ImageDraw, cx: float, eye_y: float, t: float, seed: int = 0, scale: float = 1.0):
    """Exact @shreyesbagall animated cyan paper-cut teardrops streaming from BOTH eyes!"""
    for side in (-1, 1):
        for k in range(2):
            phase = ((t * 1.35 + k * 0.48 + (0.14 if side > 0 else 0.0) + seed * 0.17) % 1.0)
            tx = cx + side * (42 + 6 * math.sin(phase * 3.0)) * scale
            ty = eye_y + (24 + phase * 112) * scale
            sz = (1.0 - 0.18 * phase) * 16 * scale
            # Teardrop polygon (point up, rounded bottom)
            pts = [
                (tx, ty - sz * 1.45),
                (tx + sz * 0.72, ty - sz * 0.15),
                (tx + sz * 0.82, ty + sz * 0.45),
                (tx, ty + sz * 1.0),
                (tx - sz * 0.82, ty + sz * 0.45),
                (tx - sz * 0.72, ty - sz * 0.15),
            ]
            d.polygon(pts, fill=TEAR_CYAN, outline=INK, width=max(2, int(3 * scale)))
            # Crisp white specular dot
            d.ellipse([tx - sz * 0.35, ty - sz * 0.1, tx - sz * 0.05, ty + sz * 0.25], fill=(255, 255, 255))


# ---------------------------------------------------------------------------
# 5. Articulated 2D PaperPuppet Rig (zero brass rivets!)
# ---------------------------------------------------------------------------
def draw_prop(d: ImageDraw.ImageDraw, prop: str, hx: float, hy: float, angle_deg: float, sc: float):
    ang = math.radians(angle_deg)
    ca, sa = math.cos(ang), math.sin(ang)
    def rot(px, py):
        return (hx + (px * ca - py * sa) * sc, hy + (px * sa + py * ca) * sc)

    if prop == "bat":
        # Grip
        w_pts = [rot(-8, 12), rot(8, 12), rot(9, -68), rot(-9, -68)]
        d.polygon(w_pts, fill=(92, 62, 42), outline=INK, width=max(2, int(3 * sc)))
        # Blade
        b_pts = [rot(-24, -66), rot(24, -66), rot(26, -245), rot(-26, -245)]
        d.polygon(b_pts, fill=(224, 188, 118), outline=INK, width=max(2, int(4 * sc)))
        d.line([rot(0, -68), rot(0, -238)], fill=(176, 138, 76), width=max(2, int(3 * sc)))
    elif prop == "hockey":
        pts = [rot(-9, 18), rot(9, 18), rot(9, -210), rot(-9, -210)]
        d.polygon(pts, fill=(242, 138, 46), outline=INK, width=max(2, int(4 * sc)))
        # Blue grip tape
        gp = [rot(-10, -2), rot(10, -2), rot(10, -88), rot(-10, -88)]
        d.polygon(gp, fill=INDIA_BLUE, outline=INK, width=max(2, int(3 * sc)))
        # Hook curve
        hk = [rot(-9, -206), rot(9, -206), rot(44, -232), rot(64, -214), rot(54, -190), rot(34, -194), rot(16, -182)]
        d.polygon(hk, fill=(242, 138, 46), outline=INK, width=max(2, int(4 * sc)))
    elif prop == "bottle":
        draw_ink_rect(d, [hx - 19 * sc, hy - 46 * sc, hx + 19 * sc, hy + 24 * sc], fill=(128, 208, 242), width=max(2, int(3 * sc)), radius=int(8 * sc))
        draw_ink_rect(d, [hx - 9 * sc, hy - 58 * sc, hx + 9 * sc, hy - 44 * sc], fill=INDIA_BLUE, width=max(2, int(2 * sc)), radius=int(3 * sc))
    elif prop == "trophy":
        # Golden World Cup trophy
        c = (248, 206, 52)
        d.rounded_rectangle([hx - 56 * sc, hy + 28 * sc, hx + 56 * sc, hy + 56 * sc], radius=6, fill=(78, 56, 36), outline=INK, width=4)
        d.polygon([(hx - 24 * sc, hy + 28 * sc), (hx + 24 * sc, hy + 28 * sc), (hx + 12 * sc, hy - 22 * sc), (hx - 12 * sc, hy - 22 * sc)], fill=c, outline=INK, width=4)
        d.pieslice([hx - 62 * sc, hy - 124 * sc, hx + 62 * sc, hy + 4 * sc], start=0, end=180, fill=c, outline=INK, width=4)
        # Handles
        d.arc([hx - 88 * sc, hy - 98 * sc, hx - 32 * sc, hy - 28 * sc], start=90, end=270, fill=c, width=max(4, int(10 * sc)))
        d.arc([hx + 32 * sc, hy - 98 * sc, hx + 88 * sc, hy - 28 * sc], start=270, end=90, fill=c, width=max(4, int(10 * sc)))
        d.ellipse([hx - 48 * sc, hy - 58 * sc, hx + 48 * sc, hy - 34 * sc], fill=(255, 232, 118), outline=INK, width=3)


OUTFITS = {
    "india_5":      {"top": INDIA_BLUE, "accent": INDIA_ORANGE, "pants": INDIA_BLUE, "num": "5", "pads": False},
    "india_5_pads": {"top": INDIA_BLUE, "accent": INDIA_ORANGE, "pants": INDIA_BLUE, "num": "5", "pads": True},
    "india_plain":  {"top": INDIA_BLUE, "accent": INDIA_ORANGE, "pants": INDIA_BLUE, "num": "",  "pads": False},
    "child_yellow": {"top": (248, 224, 52), "accent": (232, 128, 38), "pants": (246, 242, 230), "num": "", "pads": False},
    "purple_casual":{"top": (162, 116, 228), "accent": (122, 82, 186), "pants": (62, 92, 148), "num": "", "pads": False},
    "orange_train": {"top": (246, 152, 68), "accent": (212, 108, 38), "pants": (62, 92, 148), "num": "", "pads": False},
    "yellow_bib":   {"top": (248, 214, 54), "accent": (222, 168, 28), "pants": (53, 108, 249), "num": "", "pads": False},
    "aus_yellow":   {"top": (248, 218, 42), "accent": (48, 138, 72), "pants": (248, 218, 42), "num": "", "pads": False},
    "dad_teal":     {"top": (62, 186, 168), "accent": (42, 138, 126), "pants": (84, 86, 102), "num": "", "pads": False},
    "dad_cream":    {"top": (246, 240, 224), "accent": (208, 198, 178), "pants": (92, 92, 104), "num": "", "pads": False},
    "mom_pink":     {"top": (242, 114, 158), "accent": (202, 74, 118), "pants": (108, 62, 96), "num": "", "pads": False},
    "coach_blue":   {"top": (64, 112, 186), "accent": (242, 240, 232), "pants": (72, 76, 92), "num": "", "pads": False},
    "bro_red":      {"top": (236, 98, 86), "accent": (196, 62, 54), "pants": (62, 86, 132), "num": "", "pads": False},
    "bro_blue":     {"top": (84, 176, 236), "accent": (48, 128, 186), "pants": (72, 76, 92), "num": "", "pads": False},
}


def draw_puppet(
    canvas: Image.Image,
    heads: dict[str, Image.Image],
    *,
    x: float,
    foot_y: float,
    scale: float = 1.0,
    outfit: str = "india_5",
    head_key: str = "hero_smile",
    head_tilt: float = 0.0,
    l_arm=(158, 12),   # (upper_deg, lower_rel_deg); 0=right, 90=down, 180=left, -90=up
    r_arm=(22, -12),
    l_prop: str = "",
    r_prop: str = "",
    l_prop_ang: float = 0.0,
    r_prop_ang: float = 0.0,
    crying: bool = False,
    t: float = 0.0,
    gloves: bool = False,
    wet_drops: bool = False,
    shadow: bool = True,
    chest_placard: str = "",
):
    """Draw a grounded full-body @shreyesbagall paper-cut puppet (head sprite + inked vector body, ZERO brass pins!)."""
    d = ImageDraw.Draw(canvas, "RGBA")
    of = OUTFITS.get(outfit, OUTFITS["india_5"])
    sc = scale

    hip_y = foot_y - 340 * sc
    # Subtle living breathing & micro-weight shift so NO puppet ever looks frozen!
    breath = math.sin(t * 2.6 + x * 0.017) * 3.8 * sc
    micro_sway = math.sin(t * 1.45 + x * 0.013) * 1.6
    sh_y = hip_y - 252 * sc + breath
    neck_y = sh_y - 24 * sc
    torso_w = 104 * sc

    if shadow:
        d.ellipse([x - 128 * sc, foot_y - 18 * sc, x + 128 * sc, foot_y + 22 * sc], fill=(18, 16, 24, 82))

    # Legs (thicker natural proportions!)
    for side in (-1, 1):
        lx = x + side * 42 * sc
        draw_limb_capsule(d, (lx, hip_y + 6 * sc), (lx + side * 4 * sc, foot_y - 18 * sc), 50 * sc, of["pants"], width=max(2, int(4 * sc)))
        # Subtle right-side painted shading strip
        sh_leg = tuple(max(0, c - 26) for c in of["pants"])
        d.line([(lx + 11 * sc, hip_y + 26 * sc), (lx + 14 * sc, foot_y - 26 * sc)], fill=sh_leg, width=max(3, int(9 * sc)))
        # Shoe
        d.ellipse([lx - 38 * sc, foot_y - 26 * sc, lx + 38 * sc, foot_y + 10 * sc], fill=(44, 34, 32), outline=INK, width=max(2, int(4 * sc)))

    # Cricket pads (fuller curved white batting pads with soft shade!)
    if of["pads"]:
        for side in (-1, 1):
            px0 = x + side * 42 * sc - 39 * sc
            px1 = x + side * 42 * sc + 39 * sc
            py0 = hip_y + 84 * sc
            py1 = foot_y - 6 * sc
            draw_ink_rect(d, [px0, py0, px1, py1], fill=CREAM_PAD, width=max(2, int(4 * sc)), radius=int(16 * sc))
            d.rounded_rectangle([px0 + (px1 - px0) * 0.62, py0 + 6 * sc, px1 - 4 * sc, py1 - 6 * sc], radius=int(10 * sc), fill=(224, 218, 206, 175))
            for k in (0.28, 0.56):
                d.line([(px0 + 6 * sc, py0 + (py1 - py0) * k), (px1 - 6 * sc, py0 + (py1 - py0) * k)], fill=(192, 184, 172), width=max(2, int(3 * sc)))
            d.line([(px0 + 2 * sc, py0 + (py1 - py0) * 0.72), (px1 - 2 * sc, py0 + (py1 - py0) * 0.72)], fill=INK, width=max(2, int(4 * sc)))

    # Neck (natural slightly wider proportion + chin shadow!)
    d.rectangle([x - 24 * sc, neck_y - 26 * sc, x + 24 * sc, sh_y + 20 * sc], fill=SKIN_TAN, outline=INK, width=max(2, int(4 * sc)))
    d.rectangle([x - 21 * sc, neck_y - 10 * sc, x + 21 * sc, neck_y + 12 * sc], fill=(182, 118, 72))

    # Organic rounded-shoulder tapered torso (curvy waist/hip silhouette!)
    if outfit == "child_yellow":
        t_poly = [
            (x - torso_w * 0.92, sh_y), (x + torso_w * 0.92, sh_y),
            (x + torso_w * 1.18, hip_y + 52 * sc), (x - torso_w * 1.18, hip_y + 52 * sc),
        ]
    else:
        t_poly = [
            (x - torso_w * 0.96, sh_y + 12 * sc), (x - torso_w * 0.65, sh_y - 4 * sc),
            (x + torso_w * 0.65, sh_y - 4 * sc), (x + torso_w * 0.96, sh_y + 12 * sc),
            (x + torso_w * 0.78, hip_y - 76 * sc), (x + torso_w * 0.92, hip_y + 24 * sc),
            (x - torso_w * 0.92, hip_y + 24 * sc), (x - torso_w * 0.78, hip_y - 76 * sc),
        ]
    d.polygon(t_poly, fill=of["top"], outline=INK, width=max(2, int(4 * sc)))
    # Painterly right-side torso shadow fold so jersey matches shaded AI head!
    t_sh = tuple(max(0, c - 28) for c in of["top"])
    d.polygon([
        (x + torso_w * 0.25, sh_y + 12 * sc), (x + torso_w * 0.90, sh_y + 16 * sc),
        (x + torso_w * 0.74, hip_y - 76 * sc), (x + torso_w * 0.86, hip_y + 18 * sc),
        (x + torso_w * 0.34, hip_y + 18 * sc),
    ], fill=t_sh + (115,))

    # Collar V-accent
    d.polygon([(x - 42 * sc, sh_y - 2 * sc), (x + 42 * sc, sh_y - 2 * sc), (x, sh_y + 72 * sc)], fill=of["accent"], outline=INK, width=max(2, int(3 * sc)))
    d.polygon([(x - 28 * sc, sh_y - 4 * sc), (x + 28 * sc, sh_y - 4 * sc), (x, sh_y + 44 * sc)], fill=SKIN_TAN)

    # Jersey number ("5" crisp bold white with #130F0B outline!)
    if of["num"]:
        fn = get_font(max(24, int(134 * sc)))
        d.text((x, sh_y + 148 * sc), of["num"], font=fn, fill=(252, 250, 246), anchor="mm", stroke_width=max(2, int(6 * sc)), stroke_fill=INK)

    # Optional yellow NO. 3 placard overlay (S16)
    if chest_placard:
        pw, ph = 166 * sc, 158 * sc
        px0, py0 = x - pw / 2, sh_y + 92 * sc
        draw_ink_rect(d, [px0 + 6, py0 + 8, px0 + pw + 6, py0 + ph + 8], fill=(0, 0, 0, 72), outline=(0, 0, 0, 0), width=0, radius=int(10 * sc))
        draw_ink_rect(d, [px0, py0, px0 + pw, py0 + ph], fill=YELLOW_STRIP, width=max(3, int(5 * sc)), radius=int(10 * sc))
        d.text((x, py0 + 38 * sc), "NO.", font=get_font(max(18, int(46 * sc))), fill=INK, anchor="mm")
        d.text((x, py0 + 106 * sc), chest_placard, font=get_font(max(28, int(98 * sc))), fill=ACTIVE_RED, anchor="mm")

    # Articulated fuller arms + optional held props
    for side, (u_deg, l_deg), prop, p_ang in [(-1, l_arm, l_prop, l_prop_ang), (1, r_arm, r_prop, r_prop_ang)]:
        sx, sy = x + side * (torso_w * 0.88), sh_y + 24 * sc
        ua = math.radians(u_deg)
        la = math.radians(u_deg + l_deg)
        ex = sx + math.cos(ua) * 124 * sc
        ey = sy + math.sin(ua) * 124 * sc
        hx = ex + math.cos(la) * 116 * sc
        hy = ey + math.sin(la) * 116 * sc
        draw_limb_capsule(d, (sx, sy), (ex, ey), 38 * sc, of["top"], width=max(2, int(4 * sc)))
        draw_limb_capsule(d, (ex, ey), (hx, hy), 33 * sc, of["top"], width=max(2, int(4 * sc)))
        # Cuff
        d.ellipse([hx - 17 * sc, hy - 17 * sc, hx + 17 * sc, hy + 17 * sc], fill=of["accent"], outline=INK, width=max(2, int(3 * sc)))
        if prop:
            draw_prop(d, prop, hx, hy, p_ang, sc)
        # Hand / batting glove
        hand_col = (248, 248, 244) if gloves else SKIN_TAN
        d.ellipse([hx - 23 * sc, hy - 22 * sc, hx + 23 * sc, hy + 22 * sc], fill=hand_col, outline=INK, width=max(2, int(4 * sc)))
        if gloves:
            d.line([(hx - 14 * sc, hy + 6 * sc), (hx + 14 * sc, hy + 6 * sc)], fill=INDIA_ORANGE, width=max(2, int(4 * sc)))

    # Head sprite (natural editorial head-to-body ratio matching @shreyesbagall!)
    h_sp = heads.get(head_key) or heads.get("hero_smile")
    if h_sp is not None:
        head_scale = sc * 0.80
        head_cy = neck_y - 102 * sc + breath * 0.42
        paste_rotated(canvas, h_sp, x, head_cy, angle_deg=head_tilt + micro_sway, scale=head_scale)

    # Animated cyan paper-cut teardrops directly over the eye anchors!
    if crying:
        draw_teardrops(d, x, neck_y - 96 * sc, t, seed=int(x), scale=sc * 0.96)

    # Wet shower droplets (S16!)
    if wet_drops:
        for k in range(5):
            ph = ((t * 1.6 + k * 0.21) % 1.0)
            wx = x + (-88 + k * 44) * sc
            wy = neck_y - 156 * sc + ph * 210 * sc
            d.ellipse([wx - 6 * sc, wy - 9 * sc, wx + 6 * sc, wy + 9 * sc], fill=(168, 228, 255), outline=INK, width=2)


# ---------------------------------------------------------------------------
# 6. Exact @shreyesbagall Yellow Top Banner + White Torn Caption Strip + Wipes
# ---------------------------------------------------------------------------
_STRIP_CACHE: dict = {}


def make_yellow_top_strip(text: str, tilt_deg: float = -1.6) -> Image.Image:
    key = ("y", text, tilt_deg)
    if key in _STRIP_CACHE:
        return _STRIP_CACHE[key]
    # Chunky edge-to-edge mobile punch matching @shreyesbagall!
    sz = 128
    f = get_font(sz)
    while f.getlength(text) > 890 and sz > 68:
        sz -= 3; f = get_font(sz)
    tw = int(f.getlength(text))
    pw, ph = tw + 114, sz + 56
    im = Image.new("RGBA", (pw + 52, ph + 52), (0, 0, 0, 0))
    rnd = random.Random(hash(text) & 0xFFFF)
    top = [(26 + x, 26 + rnd.randint(-3, 4)) for x in range(0, pw + 1, 20)]
    right = [(26 + pw + rnd.randint(-8, 7), 26 + y) for y in range(0, ph + 1, 13)]
    bot = [(26 + x, 26 + ph + rnd.randint(-4, 3)) for x in range(pw, -1, -20)]
    left = [(26 + rnd.randint(-7, 8), 26 + y) for y in range(ph, -1, -13)]
    poly = top + right + bot + left
    sh = Image.new("RGBA", im.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).polygon([(px + 5, py + 8) for px, py in poly], fill=(0, 0, 0, 108))
    im = Image.alpha_composite(im, sh.filter(ImageFilter.GaussianBlur(6)))
    d = ImageDraw.Draw(im)
    d.polygon(poly, fill=YELLOW_STRIP + (255,))
    d.text((26 + pw / 2, 26 + ph / 2 + 5), text, font=f, fill=INK + (255,), anchor="mm")
    res = im.rotate(tilt_deg, resample=Image.BICUBIC, expand=True)
    _STRIP_CACHE[key] = res
    return res


def chunk_caption_words(words: list[list]) -> list[list[list]]:
    """Group into crisp 2-4 word chunks matching @shreyesbagall (1 word on dramatic single beats)."""
    n = len(words)
    if n <= 3:
        return [words]
    if n == 4:
        return [words[:2], words[2:]]
    sizes, rem = [], n
    while rem > 0:
        if rem == 4:
            sizes.extend([2, 2]); rem = 0
        elif rem == 2:
            sizes.append(2); rem = 0
        else:
            sizes.append(3); rem -= 3
    out, i = [], 0
    for s in sizes:
        out.append(words[i:i + s]); i += s
    return out


def _clean_cap_word(w: str) -> str:
    return (
        str(w)
        .replace("...", "")
        .replace("\u2026", "")
        .replace("\u2014", "")
        .replace("\u2013", "")
        .strip(",.!?:;\"'()")
        .upper()
    )


def make_white_caption_strip(labels: list[str], active_idx: int) -> Image.Image:
    key = ("w", tuple(labels), active_idx)
    if key in _STRIP_CACHE:
        return _STRIP_CACHE[key]
    sz = 92
    f = get_font(sz)
    space = 26
    while (sum(f.getlength(w) for w in labels) + space * max(0, len(labels) - 1)) > 860 and sz > 58:
        sz -= 3; f = get_font(sz)
    f_act = get_font(int(sz * 1.05))
    widths = [(f_act if i == active_idx else f).getlength(w) for i, w in enumerate(labels)]
    tw = sum(widths) + space * max(0, len(labels) - 1)
    pw, ph = int(tw + 84), sz + 44
    im = Image.new("RGBA", (pw + 50, ph + 44), (0, 0, 0, 0))
    rnd = random.Random(hash(tuple(labels)) & 0xFFFF)
    # Fine deckle top/bottom + jagged fibrous torn left/right edges
    top = [(25 + x, 22 + rnd.randint(-2, 3)) for x in range(0, pw + 1, 16)]
    right = [(25 + pw + rnd.randint(-8, 8), 22 + y) for y in range(0, ph + 1, 9)]
    bot = [(25 + x, 22 + ph + rnd.randint(-3, 2)) for x in range(pw, -1, -16)]
    left = [(25 + rnd.randint(-8, 8), 22 + y) for y in range(ph, -1, -9)]
    poly = top + right + bot + left
    sh = Image.new("RGBA", im.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).polygon([(px + 4, py + 7) for px, py in poly], fill=(0, 0, 0, 108))
    im = Image.alpha_composite(im, sh.filter(ImageFilter.GaussianBlur(6)))
    d = ImageDraw.Draw(im)
    d.polygon(poly, fill=WHITE_STRIP + (255,))
    # NO underline bar! Active = #E23F26 vermilion red with subtle +5% scale & -3px micro-hop!
    x = 25 + (pw - tw) / 2.0
    ty = 22 + ph / 2.0 + 3
    for i, (w_txt, wd) in enumerate(zip(labels, widths)):
        is_act = (i == active_idx)
        col = ACTIVE_RED if is_act else INK
        d.text((x, ty - (3 if is_act else 0)), w_txt, font=(f_act if is_act else f), fill=col + (255,), anchor="lm")
        x += wd + space
    _STRIP_CACHE[key] = im
    return im


def apply_overlays(canvas: Image.Image, sc: dict, t: float, dur: float) -> Image.Image:
    """Apply exact Y=16.1% yellow torn banner (spring overshoot pop!) + Y=76.0% white torn caption strip."""
    # Top yellow strip (omitted on S08 & S21 just like @shreyesbagall!)
    ts1 = (sc.get("top_strip") or "").strip().upper()
    ts2 = (sc.get("top_strip_2") or "").strip().upper()
    if ts1:
        use_txt = ts1
        pop_t = t
        if ts2 and t >= dur * 0.46:
            use_txt = ts2
            pop_t = t - dur * 0.46
        strip = make_yellow_top_strip(use_txt, tilt_deg=-1.6 if use_txt == ts1 else 1.2)
        if pop_t < 0.22:
            sc_pop = max(0.25, ease_out_back(pop_t / 0.22, s=1.8))
            st_im = strip.resize((max(1, int(strip.width * sc_pop)), max(1, int(strip.height * sc_pop))), Image.BICUBIC)
            alpha = st_im.getchannel("A").point(lambda v: int(v * min(1.0, pop_t / 0.08)))
            canvas.paste(st_im.convert("RGB"), (int(W / 2 - st_im.width / 2), int(H * 0.161 - st_im.height / 2)), alpha)
        else:
            canvas.paste(strip, (int(W / 2 - strip.width / 2), int(H * 0.161 - strip.height / 2)), strip)

    # Bottom white torn caption strip at Y = 76.0% H (1460 px) with subtle chunk-change settle pop!
    words = sc.get("words") or []
    if words:
        chunks = chunk_caption_words(words)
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
        labels = [_clean_cap_word(w[2]) for w in ch]
        cap = make_white_caption_strip(labels, active)
        dt_ch = max(0.0, t - (ch[0][0] - 0.02))
        if dt_ch < 0.12:
            c_sc = 1.0 + 0.048 * (1.0 - ease_out_cubic(dt_ch / 0.12))
            cap_im = cap.resize((max(1, int(cap.width * c_sc)), max(1, int(cap.height * c_sc))), Image.BICUBIC)
        else:
            cap_im = cap
        canvas.paste(cap_im, (int(W / 2 - cap_im.width / 2), int(H * 0.760 - cap_im.height / 2)), cap_im)
    return canvas


def _smoothstep(x: float) -> float:
    return x * x * x * (x * (x * 6 - 15) + 10)


def xerox_torn_wipe(prev_img: Image.Image, cur_img: Image.Image, p: float, direction: str, seed: int) -> Image.Image:
    """Exact @shreyesbagall 12-frame jagged white fibrous torn-paper wipe (h_rl or v_bt)."""
    a = np.asarray(prev_img)
    b = np.asarray(cur_img)
    rng = random.Random(seed * 97 + 13)
    s = _smoothstep(max(0.0, min(1.0, p)))

    if direction == "v_bt":
        # Bottom -> Top vertical torn edge sweeping upward
        pts = np.cumsum([rng.uniform(-11, 11) for _ in range(W // 20 + 2)])
        pts = np.clip(pts - pts.mean(), -30, 30)
        jag = np.interp(np.arange(W), np.arange(len(pts)) * 20, pts)
        edge_y = (1.0 - s) * (H + 90) - 45 + jag
        Y = np.arange(H)[:, None]
        E = edge_y[None, :]
        out = np.where((Y > E)[..., None], b, a).copy()
        tear = (Y <= E) & (Y > E - 18)
        sh = (Y <= E - 18) & (Y > E - 34)
        out[tear] = TEAR_WHITE
        out[sh] = (out[sh].astype(np.float32) * 0.68).astype(np.uint8)
        return Image.fromarray(out)

    # Default: Right -> Left horizontal torn edge sweeping leftward
    pts = np.cumsum([rng.uniform(-11, 11) for _ in range(H // 22 + 2)])
    pts = np.clip(pts - pts.mean(), -32, 32)
    jag = np.interp(np.arange(H), np.arange(len(pts)) * 22, pts)
    edge_x = (1.0 - s) * (W + 110) - 55 + jag
    X = np.arange(W)[None, :]
    E = edge_x[:, None]
    out = np.where((X > E)[..., None], b, a).copy()
    tear = (X <= E) & (X > E - 18)
    sh = (X <= E - 18) & (X > E - 34)
    out[tear] = TEAR_WHITE
    out[sh] = (out[sh].astype(np.float32) * 0.68).astype(np.uint8)
    return Image.fromarray(out)


# ---------------------------------------------------------------------------
# 6b. Literal Visual Metaphor Builders (Mithali 46.16s / Dhc_UnyBqo7 blueprint)
# ---------------------------------------------------------------------------
def draw_rain_overlay(d: ImageDraw.ImageDraw, t: float, *, count: int = 58, col=(212, 232, 252, 130), seed: int = 19) -> None:
    """Slanted diagonal monsoon rain streaks for gut-punch / grind beats."""
    rnd = random.Random(seed)
    for _ in range(count):
        bx = rnd.uniform(-120, W + 160)
        by = rnd.uniform(0, H)
        spd = rnd.uniform(1180, 1780)
        ln = rnd.uniform(48, 92)
        yy = (by + t * spd) % (H + 140) - 70
        xx = (bx - t * spd * 0.22) % (W + 220) - 110
        d.line([(xx, yy), (xx - ln * 0.22, yy + ln)], fill=col, width=3)


def draw_speech_bubble(
    d: ImageDraw.ImageDraw,
    text: str,
    cx: float,
    cy: float,
    *,
    fill=(252, 250, 244),
    text_col=INK,
    tail_dir: str = "bl",
    font_sz: int = 58,
) -> None:
    """Crisp paper-cut speech bubble for prophecy / turning-point dialogue beats."""
    lbl = text.strip().upper()
    f = get_font(font_sz)
    while f.getlength(lbl) > 460 and font_sz > 34:
        font_sz -= 3
        f = get_font(font_sz)
    bw = int(f.getlength(lbl) + 64)
    bh = int(font_sz + 46)
    x0, y0 = cx - bw / 2, cy - bh / 2
    x1, y1 = cx + bw / 2, cy + bh / 2
    # Soft drop shadow
    d.rounded_rectangle([x0 + 5, y0 + 7, x1 + 5, y1 + 7], radius=28, fill=(0, 0, 0, 88))
    # Tail triangle
    if tail_dir == "br":
        tail = [(x1 - 76, y1 - 8), (x1 - 38, y1 - 8), (x1 - 18, y1 + 42)]
    else:
        tail = [(x0 + 38, y1 - 8), (x0 + 76, y1 - 8), (x0 + 18, y1 + 42)]
    d.polygon(tail, fill=fill + (255,), outline=INK, width=5)
    d.rounded_rectangle([x0, y0, x1, y1], radius=28, fill=fill + (255,), outline=INK, width=5)
    # Seamless fill over inner tail seam
    if tail_dir == "br":
        d.line([(x1 - 72, y1 - 2), (x1 - 42, y1 - 2)], fill=fill + (255,), width=8)
    else:
        d.line([(x0 + 42, y1 - 2), (x0 + 72, y1 - 2)], fill=fill + (255,), width=8)
    d.text((cx, cy + 3), lbl, font=f, fill=text_col + (255,), anchor="mm")


def draw_split_crossroads(
    left_img: Image.Image,
    right_img: Image.Image,
    t: float,
    *,
    left_label: str = "",
    right_label: str = "",
    left_col=(226, 63, 38),
    right_col=(53, 108, 249),
    label_y_frac: float = 0.295,
    seed: int = 11,
) -> Image.Image:
    """Act 1 crossroads split-screen (11-13s): jagged white paper tear dividing Choice A vs Choice B."""
    la = np.asarray(left_img.convert("RGB"))
    ra = np.asarray(right_img.convert("RGB"))
    rng = random.Random(seed * 41 + 7)
    pts = np.cumsum([rng.uniform(-9, 9) for _ in range(H // 26 + 2)])
    pts = np.clip(pts - pts.mean(), -22, 22)
    sway = math.sin(t * 2.2) * 5.0
    jag = np.interp(np.arange(H), np.arange(len(pts)) * 26, pts) + sway
    split_x = W / 2.0 + jag
    X = np.arange(W)[None, :]
    S = split_x[:, None]
    out = np.where((X < S)[..., None], la, ra).copy()
    tear = np.abs(X - S) <= 10
    sh = (X > S + 10) & (X <= S + 24)
    out[tear] = TEAR_WHITE
    out[sh] = (out[sh].astype(np.float32) * 0.68).astype(np.uint8)
    canvas = Image.fromarray(out)
    d = ImageDraw.Draw(canvas, "RGBA")
    ly = H * label_y_frac
    for lbl, cx, col in ((left_label, W * 0.25, left_col), (right_label, W * 0.75, right_col)):
        if not lbl:
            continue
        txt = lbl.strip().upper()
        f = get_font(62)
        pw = int(f.getlength(txt) + 52)
        ph = 86
        x0, y0 = cx - pw / 2, ly - ph / 2
        draw_ink_rect(d, [x0 + 5, y0 + 7, x0 + pw + 5, y0 + ph + 7], fill=(0, 0, 0, 95), outline=(0, 0, 0, 0), width=0, radius=12)
        draw_ink_rect(d, [x0, y0, x0 + pw, y0 + ph], fill=col + (255,), width=5, radius=12)
        d.text((cx, ly + 3), txt, font=f, fill=(252, 250, 244, 255), anchor="mm")
    return canvas


def draw_memorial_diya_rain(
    canvas: Image.Image,
    t: float,
    *,
    object_type: str = "cap",
    accent_col=(53, 108, 249),
    bg_top=(28, 38, 68),
    bg_bot=(66, 78, 112),
    seed: int = 18,
) -> Image.Image:
    """Act 2 gut-punch #2 (17-19s): stormy dusk rain, cricket stumps, memorial object + flickering diya."""
    canvas.paste(make_gradient(bg_top, bg_bot), (0, 0))
    d = ImageDraw.Draw(canvas, "RGBA")
    # Dark wet stadium ground / pitch plank
    d.rectangle([0, 1280, W, H], fill=(42, 50, 62), outline=INK, width=4)
    d.polygon([(260, 1280), (820, 1280), (990, H), (90, H)], fill=(86, 80, 68), outline=INK, width=3)
    # Wet rain reflection puddles
    for px, py, rw in ((260, 1460, 92), (760, 1520, 110)):
        d.ellipse([px - rw, py - 14, px + rw, py + 14], fill=(118, 142, 172, 110))
    # Wooden stumps center-left
    st_x, st_bot = 365, 1390
    for ox in (-52, 0, 52):
        draw_ink_rect(d, [st_x + ox - 12, st_bot - 360, st_x + ox + 12, st_bot], fill=(214, 176, 112), width=5, radius=6)
    draw_ink_rect(d, [st_x - 56, st_bot - 374, st_x - 2, st_bot - 356], fill=(196, 156, 94), width=4, radius=4)
    draw_ink_rect(d, [st_x + 2, st_bot - 374, st_x + 56, st_bot - 356], fill=(196, 156, 94), width=4, radius=4)
    # Memorial cap (or folded ghungroo/bat) resting on stumps or ground
    if object_type == "cap":
        d.pieslice([st_x - 98, st_bot - 436, st_x + 98, st_bot - 306], start=180, end=360, fill=accent_col, outline=INK, width=5)
        d.polygon([(st_x + 34, st_bot - 374), (st_x + 158, st_bot - 362), (st_x + 142, st_bot - 336), (st_x + 22, st_bot - 356)], fill=accent_col, outline=INK, width=5)
        d.ellipse([st_x - 14, st_bot - 446, st_x + 14, st_bot - 424], fill=(246, 208, 62), outline=INK, width=3)
    # Single warm flickering diya right beside stumps
    dx, dy = 670, 1372
    flick = 1.0 + 0.14 * math.sin(t * 11.5) + 0.06 * math.cos(t * 19.3)
    draw_glow_disc(d, dx, dy - 78, 220 * flick, (255, 196, 72), max_alpha=115, rings=7)
    d.ellipse([dx - 78, dy - 22, dx + 78, dy + 28], fill=(168, 76, 46), outline=INK, width=5)
    d.pieslice([dx - 78, dy - 16, dx + 78, dy + 42], start=0, end=180, fill=(142, 62, 36), outline=INK, width=5)
    d.ellipse([dx - 52, dy - 10, dx + 52, dy + 10], fill=(238, 178, 68), outline=INK, width=3)
    # Animated flame teardrop
    fx = dx + math.sin(t * 9.0) * 6.0
    fh = 96 * flick
    d.polygon([
        (fx, dy - 16 - fh),
        (fx + 26, dy - 24 - fh * 0.34),
        (dx + 22, dy - 6),
        (dx, dy + 2),
        (dx - 22, dy - 6),
        (fx - 26, dy - 24 - fh * 0.34),
    ], fill=(255, 174, 38), outline=INK, width=3)
    d.ellipse([dx - 13, dy - 52 * flick, dx + 13, dy - 8], fill=(255, 242, 138))
    draw_rain_overlay(d, t, count=64, seed=seed)
    draw_mood_vignette(canvas, strength=0.30, tint=(14, 18, 34))
    return canvas


def draw_empty_trophy_shelf(
    canvas: Image.Image,
    t: float,
    *,
    past_years: tuple[str, ...] = ("2005", "2017"),
    wall_top=(46, 42, 68),
    wall_bot=(86, 76, 108),
) -> Image.Image:
    """Act 2 false tragic ending (33-35s): empty wooden trophy shelf with dashed '?' cup outline."""
    canvas.paste(make_gradient(wall_top, wall_bot), (0, 0))
    d = ImageDraw.Draw(canvas, "RGBA")
    # Overhead spotlight cone hinting at empty center slot
    draw_spotlight_cone(d, W / 2, 120, W / 2, 1220, 46, 360, rgb=(255, 236, 186), alpha=30)
    # Subtle framed memory plaques for past finals
    if past_years:
        xs = [250, 830] if len(past_years) >= 2 else [250]
        for px, yr in zip(xs, past_years[:2]):
            draw_ink_rect(d, [px - 108, 630, px + 108, 790], fill=(64, 58, 86), width=5, radius=10)
            draw_ink_rect(d, [px - 92, 646, px + 92, 774], fill=(104, 96, 124), width=3, radius=6)
            d.text((px, 708), yr, font=get_font(74), fill=(214, 206, 198), anchor="mm")
            d.text((px, 756), "FINAL", font=get_font(30), fill=(182, 174, 176), anchor="mm")
    # Heavy warm wooden shelf across center
    sy = 1135
    draw_ink_rect(d, [110, sy + 16, W - 110, sy + 64], fill=(24, 20, 34, 110), outline=(0, 0, 0, 0), width=0, radius=6)
    draw_ink_rect(d, [100, sy, W - 100, sy + 44], fill=(138, 92, 56), width=5, radius=6)
    d.line([(114, sy + 14), (W - 114, sy + 14)], fill=(176, 124, 78), width=4)
    for bx in (220, W - 220):
        d.polygon([(bx - 24, sy + 44), (bx + 24, sy + 44), (bx, sy + 128)], fill=(96, 62, 38), outline=INK, width=4)
    # Dashed '?' empty trophy silhouette centered on the shelf
    pulse = 0.72 + 0.28 * math.sin(t * 3.8)
    dash_col = (248, 232, 168, int(235 * pulse))
    cx, base_y = W / 2.0, sy - 6
    draw_glow_disc(d, cx, base_y - 165, 210, (255, 224, 124), max_alpha=int(48 * pulse))
    # Dashed cup contour segments
    cup_segs = [
        ((cx - 82, base_y), (cx + 82, base_y)),
        ((cx - 82, base_y), (cx - 82, base_y - 42)),
        ((cx + 82, base_y), (cx + 82, base_y - 42)),
        ((cx - 32, base_y - 42), (cx - 22, base_y - 122)),
        ((cx + 32, base_y - 42), (cx + 22, base_y - 122)),
        ((cx - 104, base_y - 295), (cx + 104, base_y - 295)),
    ]
    for (x0, y0), (x1, y1) in cup_segs:
        dist = math.hypot(x1 - x0, y1 - y0)
        n_dash = max(2, int(dist / 26))
        for k in range(0, n_dash, 2):
            u0, u1 = k / n_dash, min(1.0, (k + 1) / n_dash)
            d.line([(x0 + (x1 - x0) * u0, y0 + (y1 - y0) * u0), (x0 + (x1 - x0) * u1, y0 + (y1 - y0) * u1)], fill=dash_col, width=7)
    for deg in range(0, 180, 20):
        a0, a1 = math.radians(deg), math.radians(deg + 11)
        d.line([
            (cx + math.cos(a0) * 104, base_y - 295 + math.sin(a0) * 172),
            (cx + math.cos(a1) * 104, base_y - 295 + math.sin(a1) * 172),
        ], fill=dash_col, width=7)
    d.text((cx, base_y - 208), "?", font=get_font(168), fill=dash_col, anchor="mm")
    draw_dust_motes(d, t, col=(255, 240, 190), max_alpha=95, speed_mul=0.6)
    draw_mood_vignette(canvas, strength=0.34, tint=(18, 16, 32))
    return canvas


def draw_marquee_reveal_arch(
    canvas: Image.Image,
    heads: dict[str, Image.Image],
    hero_name: str,
    t: float,
    *,
    outfit: str = "india_plain",
    head_key: str = "hero_smile",
    prop: str = "bat",
    gloves: bool = True,
    stars: list[tuple[float, float, float]] | None = None,
) -> Image.Image:
    """Act 3 delayed reveal (80-87%): glowing golden marquee arch + brass nameplate + puppet."""
    canvas.paste(make_gradient((30, 50, 128), (104, 146, 222), (62, 98, 188), 0.55), (0, 0))
    d = ImageDraw.Draw(canvas, "RGBA")
    if stars:
        for i, (sx, sy, sr) in enumerate(stars):
            r = max(1.5, sr * (0.65 + 0.35 * math.sin(t * 2.8 + i * 1.1)))
            d.ellipse([sx - r, sy - r, sx + r, sy + r], fill=(255, 250, 224, 210))
    draw_glow_disc(d, W // 2, 1020, 590, (255, 228, 112), max_alpha=88)
    acx, acy = W // 2, 1340
    for rw, rh, col in (
        (640, 1040, (42, 70, 162)),
        (555, 930, ARCH_GOLD),
        (465, 820, (54, 92, 186)),
        (380, 710, ARCH_GOLD),
        (295, 600, (118, 168, 242)),
    ):
        d.ellipse([acx - rw, acy - rh, acx + rw, acy + rh], fill=col, outline=INK, width=5)
    for rw, rh in ((510, 875), (338, 655)):
        for k in range(22):
            a = math.pi + k * (math.pi / 21)
            bx, by = acx + math.cos(a) * rw, acy + math.sin(a) * rh
            rr = 16 if math.sin(t * 9.0 + k * 0.9) > 0.45 else 11
            d.ellipse([bx - rr, by - rr, bx + rr, by + rr], fill=(255, 255, 232))
    d.rectangle([0, 1615, W, H], fill=(244, 214, 98), outline=INK, width=5)
    draw_puppet(
        canvas, heads, x=520, foot_y=1675, scale=1.24, outfit=outfit,
        head_key=head_key, l_arm=(132, -84), r_arm=(-38, -50),
        r_prop=prop, r_prop_ang=2, gloves=gloves, t=t,
    )
    nm = hero_name.strip().upper()
    fn_sz = 112
    fn = get_font(fn_sz)
    while fn.getlength(nm) > W - 210 and fn_sz > 62:
        fn_sz -= 4
        fn = get_font(fn_sz)
    draw_ink_rect(d, [76, 1178, W - 76, 1326], fill=(244, 198, 66), width=6, radius=18)
    draw_ink_rect(d, [90, 1192, W - 90, 1312], fill=(248, 212, 92), width=3, radius=12)
    d.text((W / 2, 1255), nm, font=fn, fill=INK, anchor="mm")
    for sx, sy, ph in ((140, 480, 0.0), (940, 500, 1.4), (240, 290, 2.5), (840, 310, 3.8)):
        draw_sparkle(d, sx, sy, 18 + 10 * math.sin(t * 6.5 + ph))
    draw_dust_motes(d, t, col=(255, 246, 188), max_alpha=125)
    return canvas


def blend_night_to_sunrise(k: float) -> Image.Image:
    """Smooth 4-stop night -> magenta -> amber -> golden-sunrise sky for poetic closing shots."""
    k = max(0.0, min(1.0, k))
    sky_a = make_gradient((24, 34, 88), (64, 78, 134))
    sky_b = make_gradient((138, 62, 132), (232, 126, 128))
    sky_c = make_gradient((234, 148, 72), (254, 218, 118))
    sky_d = make_gradient((248, 206, 92), (255, 246, 192))
    if k < 0.34:
        return Image.blend(sky_a, sky_b, k / 0.34)
    if k < 0.68:
        return Image.blend(sky_b, sky_c, (k - 0.34) / 0.34)
    return Image.blend(sky_c, sky_d, (k - 0.68) / 0.32)


# ---------------------------------------------------------------------------
# 7. Warm Karplus-Strong Acoustic Guitar + Pad + Flute/Violin BGM (-14.1 LUFS)
# ---------------------------------------------------------------------------
def _karplus_pluck(freq: float, dur_s: float, sr: int, rng: np.random.Generator, decay: float = 0.9962) -> np.ndarray:
    n = int(dur_s * sr)
    p = max(2, int(round(sr / max(40.0, freq))))
    buf = rng.uniform(-1.0, 1.0, p).astype(np.float32)
    # Warm nylon/acoustic body smoothing on initial excitation
    k = np.array([0.25, 0.5, 0.25], dtype=np.float32)
    buf = np.convolve(np.pad(buf, 1, mode="wrap"), k, mode="valid")
    out = np.zeros(n, dtype=np.float32)
    for i in range(n):
        j = i % p
        out[i] = buf[j]
        nxt = buf[(j + 1) % p]
        buf[j] = decay * 0.5 * (buf[j] + nxt)
    # Soft attack so no sharp digital click
    att = min(n, int(0.006 * sr))
    out[:att] *= np.linspace(0.0, 1.0, att, dtype=np.float32)
    return out


def synthesize_ballad_bgm(
    duration_s: float,
    out_wav: Path,
    *,
    wipe_times: list[float] | None = None,
    pivot_s: float = 26.0,
    reveal_s: float = 41.0,
    twist_s: float | None = None,
    sad_windows: list[tuple[float, float]] | None = None,
    sfx_events: dict[str, list[float]] | None = None,
    sr: int = 44100,
) -> Path:
    """Warm melodic Indian acoustic guitar + vocal-hum cello pad + soaring climax melody.

    Supports dynamic 3-Act emotional contour matching Dhc_UnyBqo7 (46.16s):
      - `sad_windows`: smoothly softens BGM (-3.5 dB) during sacrifice/loss/empty-shelf beats
      - `twist_s`: swells BGM huge (+3.5 dB) from the miracle twist through reveal & callback
      - Bridges every dramatic micro-pause continuously so dead air stays < 1%!
    """
    total_n = int(math.ceil(duration_s * sr)) + sr
    mix = np.zeros(total_n, dtype=np.float32)
    rng = np.random.default_rng(127)

    # Emotional Am -> F -> C -> G fingerpicked ballad at ~74 BPM (3.24s per bar)
    chords = [
        [110.00, 164.81, 220.00, 261.63, 329.63],  # Am
        [87.31,  130.81, 174.61, 220.00, 261.63],  # Fmaj7
        [130.81, 196.00, 261.63, 329.63, 392.00],  # C
        [98.00,  146.83, 196.00, 246.94, 392.00],  # G
    ]
    bar_s = 3.24
    pattern = [0, 2, 3, 4, 3, 2, 4, 3]
    step_s = bar_s / len(pattern)
    n_bars = int(math.ceil((duration_s + 0.5) / bar_s))
    swell_start = float(twist_s) if twist_s is not None else float(pivot_s)

    for b in range(n_bars):
        ch = chords[b % len(chords)]
        t0 = b * bar_s
        # Warm swell rises past pivot / miracle twist & holds proudly across reveal
        if t0 < swell_start:
            vol = 0.72 + 0.14 * (t0 / max(1.0, swell_start))
        elif t0 < reveal_s + 3.0:
            vol = 0.92 + 0.34 * min(1.0, (t0 - swell_start) / max(1.0, reveal_s - swell_start))
        else:
            vol = 0.90

        # Sustained warm cello/vocal-hum pad underneath (bridges every pause seamlessly!)
        i0 = int(t0 * sr)
        bn = min(int((bar_s + 0.5) * sr), total_n - i0)
        if bn > 0:
            tb = np.arange(bn, dtype=np.float32) / sr
            env = np.minimum(1.0, tb / 0.50) * np.minimum(1.0, (bar_s + 0.5 - tb) / 0.65)
            vib = 1.0 + 0.0024 * np.sin(2.0 * math.pi * 4.5 * tb)
            pad = (
                0.48 * np.sin(2 * math.pi * ch[0] * tb)
                + 0.28 * np.sin(2 * math.pi * ch[2] * np.cumsum(vib) / sr)
                + 0.16 * np.sin(2 * math.pi * ch[3] * tb)
                + 0.08 * np.sin(2 * math.pi * ch[4] * tb)
            )
            mix[i0:i0 + bn] += pad * env * 0.28 * vol

        # Fingerpicked acoustic guitar arpeggio
        for pi, note_idx in enumerate(pattern):
            ns = int((t0 + pi * step_s) * sr)
            if ns >= total_n:
                break
            pluck = _karplus_pluck(ch[note_idx], min(2.1, (total_n - ns) / sr), sr, rng)
            nl = len(pluck)
            mix[ns:ns + nl] += pluck * 0.20 * vol

        # Soaring emotional flute/violin counter-melody enters cleanly at pivot / miracle twist
        if t0 >= swell_start - 0.5:
            mel_notes = [(0, ch[4] * 2.0, 1.55), (4, ch[3] * 2.0, 1.55)]
            if b % 2 == 1:
                mel_notes = [(0, ch[3] * 2.0, 1.55), (4, ch[2] * 2.0, 1.55)]
            for step_i, mf, m_dur in mel_notes:
                ms = int((t0 + step_i * step_s) * sr)
                ml = min(int(m_dur * sr), total_n - ms)
                if ml <= 0:
                    continue
                tm = np.arange(ml, dtype=np.float32) / sr
                vib = 1.0 + 0.0032 * np.sin(2.0 * math.pi * 5.0 * tm)
                ph = 2.0 * math.pi * mf * np.cumsum(vib) / sr
                env = np.minimum(1.0, tm / 0.18) * np.minimum(1.0, (m_dur - tm) / 0.30)
                tone = 0.72 * np.sin(ph) + 0.20 * np.sin(2 * ph) + 0.08 * np.sin(3 * ph)
                mix[ms:ms + ml] += tone * env * 0.16 * vol

    # Smooth emotional ducking envelope on heartbreak / sacrifice beats (e.g. 13-19s, 31-35s)
    if sad_windows:
        dyn = np.ones(total_n, dtype=np.float32)
        ramp_n = int(0.45 * sr)
        for ws, we in sad_windows:
            s0 = max(0, int(ws * sr))
            s1 = min(total_n, int(we * sr))
            if s1 <= s0:
                continue
            target_gain = 0.66  # ~-3.6 dB softer intimate bed
            dyn[s0:s1] = np.minimum(dyn[s0:s1], target_gain)
            rs = max(0, s0 - ramp_n)
            if s0 > rs:
                dyn[rs:s0] = np.minimum(dyn[rs:s0], np.linspace(1.0, target_gain, s0 - rs, dtype=np.float32))
            re_ = min(total_n, s1 + ramp_n)
            if re_ > s1:
                dyn[s1:re_] = np.minimum(dyn[s1:re_], np.linspace(target_gain, 1.0, re_ - s1, dtype=np.float32))
        mix *= dyn

    # Subtle distant stadium cheer bed during Final / Reveal / Trophy (~78%..94%)
    c0 = int(max(0.0, reveal_s - 2.0) * sr)
    c1 = min(total_n, int(min(duration_s - 2.5, reveal_s + 6.5) * sr))
    if c1 - c0 > sr:
        cn = c1 - c0
        cr = rng.normal(0.0, 1.0, cn).astype(np.float32)
        k_lp = np.ones(27, dtype=np.float32) / 27.0
        k_sb = np.ones(95, dtype=np.float32) / 95.0
        crowd = np.convolve(np.convolve(cr, k_lp, mode="same"), k_lp, mode="same") - 0.7 * np.convolve(cr, k_sb, mode="same")
        crowd /= (float(np.max(np.abs(crowd))) or 1.0)
        tc = np.linspace(0.0, 1.0, cn, dtype=np.float32)
        c_env = np.minimum(1.0, tc / 0.25) * np.minimum(1.0, (1.0 - tc) / 0.25)
        mix[c0:c1] += crowd * c_env * 0.08

    # Soft warm hall reverb (slightly richer cinematic depth)
    rev = mix.copy()
    for d_ms, g in ((110, 0.25), (225, 0.16), (360, 0.09)):
        d = int(sr * d_ms / 1000.0)
        if d < total_n:
            rev[d:] += mix[:-d] * g

    # Cinematic story SFX: heartbeat thump (anxiety / 5 min), leather-on-willow crack (S18), reveal chime (S21)!
    if sfx_events:
        for hb_t in sfx_events.get("heartbeat", []):
            for off, gain in ((0.0, 0.34), (0.24, 0.22)):
                i0 = max(0, int((hb_t + off) * sr))
                ln = min(int(0.18 * sr), total_n - i0)
                if ln > 0:
                    th = np.arange(ln, dtype=np.float32) / sr
                    freq = 64.0 - 20.0 * (th / 0.18)
                    thump = np.sin(2.0 * math.pi * np.cumsum(freq) / sr) * np.exp(-th * 22.0) * gain
                    rev[i0:i0 + ln] += thump
        for bt in sfx_events.get("bat_crack", []):
            i0 = max(0, int(bt * sr))
            ln = min(int(0.11 * sr), total_n - i0)
            if ln > 0:
                tb = np.arange(ln, dtype=np.float32) / sr
                crack = (
                    0.58 * np.sin(2.0 * math.pi * 220.0 * tb) * np.exp(-tb * 48.0)
                    + 0.42 * np.sin(2.0 * math.pi * 1120.0 * tb) * np.exp(-tb * 115.0)
                ) * 0.46
                rev[i0:i0 + ln] += crack
        for rt in sfx_events.get("reveal_chime", []):
            for ni, nf in enumerate((523.25, 659.25, 783.99, 1046.50)):
                i0 = max(0, int((rt + ni * 0.055) * sr))
                ln = min(int(1.8 * sr), total_n - i0)
                if ln > 0:
                    tc = np.arange(ln, dtype=np.float32) / sr
                    chime = (0.72 * np.sin(2.0 * math.pi * nf * tc) + 0.28 * np.sin(2.0 * math.pi * nf * 2.0 * tc) * np.exp(-tc * 3.0)) * np.exp(-tc * 2.2) * 0.16
                    rev[i0:i0 + ln] += chime

    # Subtle paper-tear rustle on each torn-paper wipe
    if wipe_times:
        wn = int(0.22 * sr)
        tw = np.arange(wn, dtype=np.float32) / sr
        w_env = np.maximum(0.0, np.sin(math.pi * tw / 0.22)) ** 1.6
        n_raw = rng.normal(0.0, 1.0, wn).astype(np.float32)
        k = np.ones(9, dtype=np.float32) / 9.0
        for _ in range(2):
            n_raw = np.convolve(n_raw, k, mode="same")
        rustle = (n_raw / (float(np.max(np.abs(n_raw))) or 1.0)) * w_env * 0.10
        for wt in wipe_times:
            i0 = max(0, int((wt - 0.05) * sr))
            i1 = min(total_n, i0 + wn)
            if i1 > i0:
                rev[i0:i1] += rustle[:i1 - i0]

    peak = float(np.max(np.abs(rev))) or 1.0
    pcm = np.clip((rev / peak) * 0.85 * 32767.0, -32767, 32767).astype(np.int16)
    stereo = np.column_stack([pcm, pcm]).ravel()
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(stereo.tobytes())
    return out_wav


def mix_xerox_audio(
    voice_wav: Path,
    duration_s: float,
    out_wav: Path,
    *,
    wipe_times: list[float],
    pivot_s: float,
    reveal_s: float,
    twist_s: float | None = None,
    sad_windows: list[tuple[float, float]] | None = None,
    sfx_events: dict[str, list[float]] | None = None,
    target_lra: float = 3.4,
) -> Path:
    """Mix voiceover + seamless acoustic ballad BGM (~8 dB under voice) -> -14.1 LUFS / -1.3 dBTP / LRA 3.4 LU."""
    bgm_raw = out_wav.with_name("_bgm_ballad_raw.wav")
    synthesize_ballad_bgm(
        duration_s,
        bgm_raw,
        wipe_times=wipe_times,
        pivot_s=pivot_s,
        reveal_s=reveal_s,
        twist_s=twist_s,
        sad_windows=sad_windows,
        sfx_events=sfx_events,
    )
    fade_out_st = max(1.0, duration_s - 1.4)
    # Mix voice (0 dB) + warm audible BGM (-8 dB bed bridging every pause to <1% dead air) -> -14.1 LUFS / 3.4 LU LRA
    subprocess.run(
        [
            "ffmpeg", "-y", "-loglevel", "error",
            "-i", str(voice_wav),
            "-i", str(bgm_raw),
            "-filter_complex",
            f"[0:a]aformat=channel_layouts=stereo:sample_rates=44100,volume=1.00[vo];"
            f"[1:a]volume=0.41,afade=t=in:st=0:d=0.25,afade=t=out:st={fade_out_st:.2f}:d=1.3[bg];"
            "[vo][bg]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
            f"loudnorm=I=-14.1:TP=-1.3:LRA={target_lra:.1f}[aout]",
            "-map", "[aout]", "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", str(out_wav),
        ],
        check=True,
    )
    bgm_raw.unlink(missing_ok=True)
    return out_wav


def measure_audio_dead_air(audio_or_video_path: Path, *, rms_threshold: float = 250.0, window_s: float = 0.05) -> dict[str, float]:
    """Measure % of 50ms windows below `rms_threshold` (16-bit PCM). Target: < 1.0% dead air (Dhc_UnyBqo7 = 0.6%)."""
    tmp_wav = audio_or_video_path.with_name("_dead_air_probe.wav")
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(audio_or_video_path),
             "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(tmp_wav)],
            check=True,
        )
        with wave.open(str(tmp_wav), "rb") as wf:
            sr = wf.getframerate()
            pcm = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32)
    finally:
        tmp_wav.unlink(missing_ok=True)

    win = max(1, int(sr * window_s))
    n_win = len(pcm) // win
    if n_win == 0:
        return {"duration_s": 0.0, "dead_air_s": 0.0, "dead_air_pct": 0.0}
    frames = pcm[:n_win * win].reshape(n_win, win)
    rms = np.sqrt(np.mean(frames * frames, axis=1))
    quiet = int(np.sum(rms < rms_threshold))
    dur_s = len(pcm) / float(sr)
    dead_s = quiet * window_s
    return {
        "duration_s": round(dur_s, 2),
        "dead_air_s": round(dead_s, 2),
        "dead_air_pct": round(100.0 * quiet / n_win, 2),
    }
