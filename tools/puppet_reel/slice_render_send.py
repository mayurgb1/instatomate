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

# Precompute subtle 1080p cold-pressed paper micro-tooth + soft optical stage vignette (zero per-frame cost!)
_rng = np.random.default_rng(42)
_GRAIN = _rng.normal(0.0, 2.6, (H, W, 1)).astype(np.float32)
_yy = np.linspace(-1.0, 1.0, H, dtype=np.float32)[:, None]
_xx = np.linspace(-1.0, 1.0, W, dtype=np.float32)[None, :]
_VIG = (1.0 - 0.14 * np.clip((_xx * _xx * 0.85 + _yy * _yy * 0.65) ** 1.35, 0.0, 1.0))[..., None]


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


def load_panel_big(panel_idx: int, zoom: float, flip: bool, grade: str, panels_dir: str):
    img = cover(Image.open(os.path.join(panels_dir, f"p{panel_idx}.jpg")).convert("RGB"), W, H)
    # Crisp detail polish + native 1080p cold-pressed paper micro-tooth so upscaled edges look razor-sharp 1080p!
    img = img.filter(ImageFilter.UnsharpMask(radius=1.2, percent=95, threshold=2))
    arr = np.asarray(img, dtype=np.float32) * _VIG + _GRAIN
    img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    if flip:
        img = img.transpose(Image.FLIP_LEFT_RIGHT)
    if zoom and zoom > 1.01:
        cw, ch = int(W / zoom), int(H / zoom)
        ox, oy = (W - cw) // 2, int((H - ch) * 0.45)
        img = img.crop((ox, oy, ox + cw, oy + ch)).resize((W, H), Image.LANCZOS)
    if grade == "night":
        a = np.asarray(img).astype(np.float32) / 255.0
        lum = a.mean(axis=2, keepdims=True)
        tint = np.array([0.50, 0.36, 0.95], np.float32)
        img = Image.fromarray(np.clip((0.30 * a + 0.70 * lum * tint * 1.5) * 0.78 * 255, 0, 255).astype(np.uint8))
    return img.resize((int(W * 1.045) + 2, int(H * 1.045) + 2), Image.LANCZOS)


def scene_art(big, t, dur):
    p = min(1.0, t / max(dur, 0.01))
    # Smooth ease-out camera push-in with BICUBIC resampling (vastly sharper than BILINEAR!)
    z = 1.0 + 0.045 * (1.0 - (1.0 - p) * (1.0 - p))
    cx, cy = big.width / 2.0, big.height / 2.0
    cw, ch = big.width / z, big.height / z
    return big.resize((W, H), Image.BICUBIC, box=(cx - cw / 2.0, cy - ch / 2.0, cx + cw / 2.0, cy + ch / 2.0))


def split_rgba(im_rgba):
    return im_rgba.convert("RGB"), im_rgba.getchannel("A")


def torn_strip(text):
    sz = 82
    f = font(sz)
    while f.getlength(text) > 900 and sz > 48:
        sz -= 2; f = font(sz)
    tw = int(f.getlength(text))
    pw, ph = tw + 90, sz + 44
    im = Image.new("RGBA", (pw + 40, ph + 40), (0, 0, 0, 0))
    rnd = random.Random(hash(text) & 0xffff)
    top = [(20 + x, 20 + rnd.randint(0, 7)) for x in range(0, pw + 1, 14)]
    bot = [(20 + x, 20 + ph - rnd.randint(0, 7)) for x in range(pw, -1, -14)]
    poly = top + [(20 + pw, 20 + ph)] + bot
    sh = Image.new("RGBA", im.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).polygon([(x + 5, y + 7) for x, y in poly], fill=(0, 0, 0, 110))
    im = Image.alpha_composite(im, sh.filter(ImageFilter.GaussianBlur(6)))
    d = ImageDraw.Draw(im)
    d.polygon(poly, fill=PAPER + (255,))
    for _ in range(45):
        x, y = rnd.randint(24, pw + 16), rnd.randint(26, ph + 14)
        d.line([(x, y), (x + rnd.randint(4, 14), y + rnd.randint(-2, 2))], fill=(225, 218, 205, 255), width=1)
    d.text((20 + pw / 2, 20 + ph / 2 + 3), text, font=f, fill=CHARCOAL, anchor="mm")
    return split_rgba(im.rotate(1, resample=Image.BICUBIC, expand=True))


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


def render_board_frame(big, sc, t, dur, s_rgb, s_mask, bub_im, bcache):
    fr = scene_art(big, t, dur)
    k = min(1.0, t / 0.14)
    m = s_mask if k >= 0.999 else s_mask.point(lambda v: int(v * k))
    fr.paste(s_rgb, (int(W / 2 - s_rgb.width / 2), int(H * 0.215 - (1 - k) * 34 - s_rgb.height / 2)), m)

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
    fr.paste(b_rgb, (int(W / 2 - b_rgb.width / 2), int(H * 0.75 - b_rgb.height / 2)), b_mask)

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

    bcache = {}
    big = load_panel_big(sc["panel_idx"], sc.get("zoom", 1.0), bool(sc.get("flip")), sc.get("grade", ""), panels_dir)
    s_rgb, s_mask = torn_strip(sc["top_strip"])
    bub_txt = (sc.get("bubble") or "").strip().upper()
    bub_im = make_bubble(bub_txt) if bub_txt else None

    prev_last = None
    if i > 0 and prev_sc is not None:
        p_big = load_panel_big(prev_sc["panel_idx"], prev_sc.get("zoom", 1.0), bool(prev_sc.get("flip")), prev_sc.get("grade", ""), panels_dir)
        ps_rgb, ps_mask = torn_strip(prev_sc["top_strip"])
        pb_txt = (prev_sc.get("bubble") or "").strip().upper()
        pb_im = make_bubble(pb_txt) if pb_txt else None
        prev_last = render_board_frame(p_big, prev_sc, (prev_n - 1) / FPS, prev_sc["dur"], ps_rgb, ps_mask, pb_im, bcache)

    out_clip = os.path.join(clips_dir, f"seg_{i:02d}.mp4")
    ff = subprocess.Popen(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
         "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "fast", "-crf", "16",
         "-maxrate", "6500k", "-bufsize", "13000k",
         "-pix_fmt", "yuv420p", "-profile:v", "high", "-level", "4.1", out_clip],
        stdin=subprocess.PIPE,
    )
    dur = sc["dur"]
    for f in range(n):
        t = f / FPS
        fr = render_board_frame(big, sc, t, dur, s_rgb, s_mask, bub_im, bcache)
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

    # Subtle warm stadium crowd-cheer swell during the final 25% reveal climax (goosebumps immersion!)
    c_start = int(max(0.0, duration_s * 0.72) * sr)
    c_len = min(total_n - c_start, int(max(1.0, duration_s * 0.28) * sr))
    if c_len > sr // 2:
        rng_c = np.random.default_rng(2026)
        raw_c = rng_c.normal(0.0, 1.0, c_len).astype(np.float32)
        # Warm mid-band crowd texture (LP smooth then subtract ultra-low rumble)
        k_lp = np.ones(27, dtype=np.float32) / 27.0
        k_sub = np.ones(145, dtype=np.float32) / 145.0
        warm = np.convolve(np.convolve(raw_c, k_lp, mode="same"), k_lp, mode="same")
        warm = warm - np.convolve(warm, k_sub, mode="same")
        tc = np.linspace(0.0, 1.0, c_len, dtype=np.float32)
        c_env = np.minimum(1.0, tc / 0.28) * np.minimum(1.0, (1.0 - tc) / 0.18)
        crowd = (warm / (float(np.max(np.abs(warm))) or 1.0)) * c_env * 0.085
        rev[c_start : c_start + c_len] += crowd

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
    bgm_volume: float = 0.28,
) -> Path:
    """Mix synthesized emotional BGM cleanly underneath the voiceover (normalize=0 so BGM stays warm & audible!)."""
    bgm_wav = out_wav.with_name(out_wav.stem + "_bgm_raw.wav")
    synthesize_emotional_bgm(duration_s, bgm_wav, transition_times=transition_times)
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
    mixed_audio = mix_voice_with_bgm(
        work_dir / "voice_track.wav",
        total_dur,
        work_dir / "voice_with_bgm.wav",
        transition_times=trans_times,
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
