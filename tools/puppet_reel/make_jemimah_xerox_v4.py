"""Render the v4 TRUE XEROX Jemimah Rodrigues Reel (`make_jemimah_xerox_v4.py`).

Composites live animated VFX layers, exact @shreyesbagall chunky yellow top banners,
white/red torn bottom captions, buttery cinema camera drift, and 12-frame jagged fibrous
torn-paper wipes directly onto our 24 native 1080x1920 hand-painted `flux-2-dev` scenes!

Outputs:
  - tools/puppet_reel/out/jemimah_xerox/Jemimah_Rodrigues_Xerox_v4.mp4
  - tools/puppet_reel/out/jemimah_xerox/our_contact_sheet_v4_1.png
  - tools/puppet_reel/out/jemimah_xerox/our_contact_sheet_v4_2.png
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

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.puppet_reel.xerox_engine import (  # noqa: E402
    ACTIVE_RED,
    ARCH_GOLD,
    FPS,
    H,
    INK,
    TR_FRAMES,
    W,
    YELLOW_STRIP,
    apply_cinema_drift,
    apply_overlays,
    draw_dust_motes,
    draw_glow_disc,
    draw_ink_rect,
    draw_mood_vignette,
    draw_sparkle,
    draw_teardrops,
    ease_out_back,
    get_font,
    load_head_bank,
    mix_xerox_audio,
    paste_rotated,
    xerox_torn_wipe,
)

WORK_DIR = HERE / "out" / "jemimah_xerox"
SCENES_DIR = WORK_DIR / "v4_scenes"
RAW_HEADS = WORK_DIR / "heads_raw"
CLIPS_DIR = WORK_DIR / "clips_v4"
OUT_MP4 = WORK_DIR / "Jemimah_Rodrigues_Xerox_v4.mp4"

# Per-shot animated tear anchor coordinates (x, eye_y, scale) — editable after inspecting v4_sheet!
TEAR_ANCHORS: dict[int, list[tuple[float, float, float]]] = {
    1:  [(528, 498, 0.96)],
    5:  [(318, 565, 0.85)],
    9:  [(325, 580, 0.88)],
    11: [(365, 565, 0.88)],
    12: [(540, 620, 0.82)],
    22: [(380, 610, 0.85), (710, 560, 0.88)],
}

DRIFT_MODE = {
    1: "push", 2: "push", 3: "push", 4: "pull",
    5: "push", 6: "push", 7: "pull", 8: "push",
    9: "push", 10: "push_deep", 11: "push", 12: "pull",
    13: "pull", 14: "push", 15: "push", 16: "push",
    17: "push", 18: "push", 19: "pull", 20: "pull",
    21: "pull", 22: "push", 23: "pull", 24: "pull",
}

_RND = random.Random(2025)
CONF_COLS = [(248, 212, 54), (242, 92, 68), (53, 108, 249), (248, 246, 242), (76, 198, 128), (192, 118, 232)]
CONFETTI = [(_RND.uniform(20, W - 20), _RND.uniform(-300, H), _RND.uniform(190, 380), _RND.uniform(12, 22), _RND.choice(CONF_COLS), _RND.uniform(0, 6.28)) for _ in range(44)]

# Subtle micro cotton paper grain on top of painted scenes (gentle so flux-2-dev grain isn't doubled!)
_rng_g = np.random.default_rng(77)
_FINE_GRAIN = _rng_g.normal(0.0, 1.8, (H, W, 1)).astype(np.float32)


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
        x0 = cx + math.cos(a) * rad * 0.45
        y0 = cy + math.sin(a) * rad * 0.45
        x1 = cx + math.cos(a) * rad
        y1 = cy + math.sin(a) * rad
        d.line([(x0, y0), (x1, y1)], fill=c_rgba, width=5)
        d.ellipse([x1 - 5, y1 - 5, x1 + 5, y1 + 5], fill=(255, 252, 240, int(255 * fade)))


def load_scene_base(shot: int) -> Image.Image:
    p = SCENES_DIR / f"p{shot:02d}.png"
    im = Image.open(p).convert("RGB")
    if im.size != (W, H):
        sc = max(W / im.width, H / im.height)
        im = im.resize((int(round(im.width * sc)), int(round(im.height * sc))), Image.LANCZOS)
        ox, oy = (im.width - W) // 2, (im.height - H) // 2
        im = im.crop((ox, oy, ox + W, oy + H))
    return im


def apply_vfx_layer(base: Image.Image, shot: int, t: float, dur: float, mom_head: Image.Image | None) -> Image.Image:
    p = min(1.0, max(0.0, t / max(0.01, dur)))
    canvas = base.copy()
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)

    # S01..S04 warm dust motes
    if shot in (1, 2, 3, 4):
        draw_dust_motes(d, t, col=(255, 246, 200), max_alpha=95, speed_mul=0.75)

    # S05: subtle pulsing red ? accent right beside clipboard 4th row
    if shot == 5 and p > 0.48:
        sc_q = ease_out_back(min(1.0, (p - 0.48) / 0.18), s=1.8)
        d.text((772, 920), "?", font=get_font(max(12, int(118 * sc_q))), fill=ACTIVE_RED + (255,), anchor="mm", stroke_width=6, stroke_fill=INK)

    # S06: multi-depth slanted rain streaks + grass puddle ripples!
    if shot == 6:
        rnd = random.Random(31)
        for _ in range(30):
            rx = (rnd.uniform(0, W) - t * 180) % W
            ry = (rnd.uniform(0, H) + t * 760) % H
            d.line([(rx, ry), (rx - 14, ry + 42)], fill=(198, 224, 248, 95), width=2)
        for _ in range(28):
            rx = (rnd.uniform(0, W) - t * 290) % W
            ry = (rnd.uniform(0, H) + t * 1180) % H
            d.line([(rx, ry), (rx - 22, ry + 72)], fill=(228, 244, 255, 165), width=3)
        for rx, ry, ph in ((190, 1690, 0.0), (490, 1730, 0.35), (840, 1670, 0.68)):
            ru = (t * 0.9 + ph) % 1.0
            rw, rh = 18 + ru * 76, 5 + ru * 18
            d.ellipse([rx - rw, ry - rh, rx + rw, ry + rh], outline=(212, 238, 255, int(145 * (1 - ru))), width=3)

    # S07: confetti
    if shot == 7:
        draw_confetti(d, t)
        draw_dust_motes(d, t, col=(255, 242, 186), max_alpha=110)

    # S08: giant white-outlined zeros popping sequentially left & right!
    if shot == 8:
        if p > 0.08:
            sc_l = ease_out_back(min(1.0, (p - 0.08) / 0.16), s=1.6)
            d.text((225, 580), "0", font=get_font(max(12, int(350 * sc_l))), fill=(252, 250, 246, 255), anchor="mm", stroke_width=14, stroke_fill=INK)
        if p > 0.34:
            sc_r = ease_out_back(min(1.0, (p - 0.34) / 0.16), s=1.6)
            d.text((855, 580), "0", font=get_font(max(12, int(350 * sc_r))), fill=(252, 250, 246, 255), anchor="mm", stroke_width=14, stroke_fill=INK)

    # S10: thick animated swirling lavender/white anxiety vortex!
    if shot == 10:
        cx, cy = 540, 620
        pulse = 0.88 + 0.12 * math.sin(t * 10.5)
        draw_glow_disc(d, cx, cy, 420 * pulse, (168, 118, 232), max_alpha=68)
        for ring in range(6):
            r = 162 + ring * 52
            a0 = (t * 185 * (1 if ring % 2 == 0 else -1) + ring * 52) % 360
            col = (232, 214, 255, max(55, 210 - ring * 22)) if ring % 2 == 0 else (154, 112, 218, 165)
            d.arc([cx - r, cy - r * 0.56, cx + r, cy + r * 0.56], start=a0, end=a0 + 245, fill=col, width=max(5, 19 - ring * 2))

    # S11: warm glowing Mom thought bubble popping upper-right!
    if shot == 11 and p > 0.12:
        bsc = ease_out_back(min(1.0, (p - 0.12) / 0.24), s=1.6)
        bx, by, br = 770, 745, int(192 * bsc)
        draw_glow_disc(d, bx, by, 320 * bsc, (255, 232, 146), max_alpha=82)
        d.ellipse([bx - br, by - br, bx + br, by + br], fill=(254, 244, 184, 255), outline=INK, width=5)
        d.ellipse([545, 845, 583, 883], fill=(254, 244, 184, 255), outline=INK, width=4)
        canvas = Image.alpha_composite(canvas.convert("RGBA"), ov).convert("RGB")
        if mom_head is not None and bsc > 0.60:
            paste_rotated(canvas, mom_head, bx, by - 10, scale=0.80 * bsc)
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)

    # S15: animated steam puffs above shower door
    if shot == 15:
        for k in range(5):
            su = (t * 0.8 + k * 0.21) % 1.0
            d.ellipse([600 + k * 48 - 30, 560 - su * 170, 600 + k * 48 + 30, 560 - su * 170 + 56], outline=(248, 252, 255, int(205 * (1 - su))), width=5)

    # S16: ticking analog wall clock + popping NO. 3 yellow placard!
    if shot == 16:
        cx, cy = 540, 595
        draw_glow_disc(d, cx, cy, 130, (255, 232, 152), max_alpha=42)
        d.ellipse([cx - 88, cy - 88, cx + 88, cy + 88], fill=(250, 248, 242, 255), outline=INK, width=6)
        for k in range(12):
            a = k * math.pi / 6
            d.line([(cx + math.cos(a) * 66, cy + math.sin(a) * 66), (cx + math.cos(a) * 76, cy + math.sin(a) * 76)], fill=INK, width=4)
        ma = -math.pi / 2 + t * 1.4
        d.line([(cx, cy), (cx + math.cos(ma) * 62, cy + math.sin(ma) * 62)], fill=ACTIVE_RED, width=6)
        d.line([(cx, cy), (cx - 28, cy + 28)], fill=INK, width=7)
        if p > 0.44:
            sc_n = ease_out_back(min(1.0, (p - 0.44) / 0.22), s=1.7)
            pw, ph = 180 * sc_n, 166 * sc_n
            px0, py0 = 740 - pw / 2, 1080 - ph / 2
            draw_ink_rect(d, [px0, py0, px0 + pw, py0 + ph], fill=YELLOW_STRIP + (255,), width=max(3, int(5 * sc_n)), radius=10)
            d.text((740, py0 + 40 * sc_n), "NO.", font=get_font(max(12, int(46 * sc_n))), fill=INK, anchor="mm")
            d.text((740, py0 + 112 * sc_n), "3", font=get_font(max(16, int(98 * sc_n))), fill=ACTIVE_RED, anchor="mm")

    # S17: massive golden 339 towering in pink-purple sky!
    if shot == 17:
        sc339 = 1.0 + 0.032 * math.sin(t * 5.0)
        draw_glow_disc(d, 540, 620, 330, (255, 224, 96), max_alpha=58)
        d.text((540, 616), "339", font=get_font(int(365 * sc339)), fill=ARCH_GOLD + (255,), anchor="mm", stroke_width=16, stroke_fill=INK)

    # S18: red leather cricket ball + golden motion trail rocketing across!
    if shot == 18:
        for tk in range(5):
            uk = max(0.0, p - tk * 0.035)
            bx = 420 + uk * 540
            by = 1140 - math.sin(uk * math.pi) * 230
            if tk > 0:
                rr = max(6, 20 - tk * 3)
                d.ellipse([bx - rr, by - rr, bx + rr, by + rr], fill=(255, 224, 138, 165 - tk * 30))
            else:
                d.ellipse([bx - 22, by - 22, bx + 22, by + 22], fill=(216, 44, 48, 255), outline=INK, width=4)

    # S19: bold 127* + NAABAAD + confetti + sparkles!
    if shot == 19:
        draw_glow_disc(d, 770, 680, 260, (255, 226, 98), max_alpha=72)
        pop = ease_out_back(min(1.0, p / 0.24), s=1.7)
        if pop > 0.08:
            d.text((770, 680), "127*", font=get_font(max(12, int(218 * pop))), fill=ARCH_GOLD + (255,), anchor="mm", stroke_width=12, stroke_fill=INK)
        if p > 0.30:
            draw_ink_rect(d, [580, 804, 960, 916], fill=YELLOW_STRIP + (255,), width=5, radius=8)
            d.text((770, 862), "NAABAAD", font=get_font(72), fill=INK, anchor="mm")
            tw_s = 16 + 7 * math.sin(t * 7.5)
            draw_sparkle(d, 608, 594, tw_s)
            draw_sparkle(d, 938, 610, tw_s * 0.85)
        draw_confetti(d, t)

    # S20 & S23: bursting fireworks + confetti!
    if shot in (20, 23):
        draw_firework(d, 215, 535, t, 0.15, (255, 224, 96))
        draw_firework(d, 865, 515, t, 0.62, (255, 134, 178) if shot == 20 else (132, 224, 255))
        draw_confetti(d, t)

    # S21: ornate brass JEMIMAH RODRIGUES nameplate + sparkles + confetti!
    if shot == 21:
        draw_ink_rect(d, [48, 1210, W - 48, 1356], fill=(244, 198, 66, 255), width=6, radius=18)
        draw_ink_rect(d, [62, 1224, W - 62, 1342], fill=(248, 212, 92, 255), width=3, radius=12)
        d.text((W / 2, 1286), "JEMIMAH RODRIGUES", font=get_font(98), fill=INK, anchor="mm")
        for sx, sy, ph in ((140, 480, 0.0), (940, 500, 1.4), (240, 290, 2.5), (840, 310, 3.8)):
            draw_sparkle(d, sx, sy, 18 + 10 * math.sin(t * 6.5 + ph))
        draw_confetti(d, t)
        draw_dust_motes(d, t, col=(255, 246, 188), max_alpha=120)

    # S22: confetti + happy tears
    if shot == 22:
        draw_confetti(d, t)

    # S24: gentle golden dawn brightness lift + warm dust motes (NO yellow banner!)
    if shot == 24:
        k = min(1.0, max(0.0, p / 0.85))
        canvas = ImageEnhance.Brightness(canvas).enhance(0.84 + 0.24 * k)
        draw_glow_disc(d, 540, 740 - k * 140, 420, (255, 224, 118), max_alpha=int(35 + 80 * k))
        draw_dust_motes(d, t, col=(255, 246, 196), max_alpha=int(65 + 95 * k), speed_mul=0.75)

    # Animated cyan teardrops for crying beats (S01, S05, S09, S11, S12, S22)
    for tx, ty, tsc in TEAR_ANCHORS.get(shot, []):
        draw_teardrops(d, tx, ty, t, seed=int(tx), scale=tsc)

    canvas = Image.alpha_composite(canvas.convert("RGBA"), ov).convert("RGB")
    if shot in (1, 10):
        draw_mood_vignette(canvas, strength=0.20, tint=(18, 16, 36))
    return canvas


def render_frame_full(sc: dict, t: float, base_img: Image.Image, mom_head: Image.Image | None) -> Image.Image:
    shot = sc["shot"]
    fr = apply_vfx_layer(base_img, shot, t, sc["dur"], mom_head)
    fr = apply_cinema_drift(fr, t, sc["dur"], mode=DRIFT_MODE.get(shot, "push"), focus_y=0.45)
    # Subtle micro cotton grain unifying VFX + painted art
    arr = np.asarray(fr, dtype=np.float32) + _FINE_GRAIN
    fr = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    sc_ov = dict(sc, top_strip="", top_strip_2="") if shot == 24 else sc
    fr = apply_overlays(fr, sc_ov, t, sc["dur"])
    return fr


def render_scene_worker(task: dict) -> str:
    idx = task["idx"]
    sc = task["sc"]
    prev_sc = task["prev_sc"]
    n_frames = task["n_frames"]
    prev_n = task["prev_n"]

    base = load_scene_base(sc["shot"])
    mom_head = load_head_bank(RAW_HEADS).get("mom_concern") if sc["shot"] == 11 or (prev_sc and prev_sc["shot"] == 11) else None
    prev_last = None
    if idx > 0 and prev_sc is not None:
        prev_base = load_scene_base(prev_sc["shot"])
        prev_last = render_frame_full(prev_sc, (prev_n - 1) / FPS, prev_base, mom_head)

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
        fr = render_frame_full(sc, t, base, mom_head)
        if idx > 0 and f < TR_FRAMES and prev_last is not None:
            p_w = (f + 1) / (TR_FRAMES + 1)
            fr = xerox_torn_wipe(prev_last, fr, p_w, wipe_dir, seed=idx)
        ff.stdin.write(fr.tobytes())
    ff.stdin.close()
    if ff.wait() != 0:
        raise RuntimeError(f"ffmpeg failed on shot {idx + 1}")
    return str(out_clip)


def make_contact_sheet(frames: list[tuple[str, Image.Image]], out_path: Path, cols: int = 4):
    import math as _m
    tw, th = 360, 640
    rows = _m.ceil(len(frames) / cols)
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

    missing = [sc["shot"] for sc in scenes if not (SCENES_DIR / f"p{sc['shot']:02d}.png").exists()]
    if missing:
        raise SystemExit(f"Missing v4 scene PNGs: {missing}")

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
    print(f"[RENDER v4] Rendering {len(scenes)} native painted scenes ({sum(frame_counts)} frames, {sum(frame_counts)/FPS:.2f}s) on {workers} cores...", flush=True)
    with ProcessPoolExecutor(max_workers=workers) as ex:
        seg_files = list(ex.map(render_scene_worker, tasks))

    concat_txt = CLIPS_DIR / "concat.txt"
    concat_txt.write_text("\n".join(f"file '{sf}'" for sf in seg_files) + "\n", encoding="utf-8")

    total_dur = sum(frame_counts) / float(FPS)
    master_wav = WORK_DIR / "voice_with_bgm_master_v2.wav"
    if not master_wav.exists():
        wipe_times = [sf / float(FPS) for sf in start_frames[1:]]
        mix_xerox_audio(WORK_DIR / "voice_track.wav", total_dur, master_wav, wipe_times=wipe_times, pivot_s=start_frames[12] / float(FPS), reveal_s=start_frames[20] / float(FPS))

    subprocess.run(
        [
            "ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(concat_txt),
            "-i", str(master_wav),
            "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", str(OUT_MP4),
        ],
        check=True,
    )
    print(f"[DONE v4] {OUT_MP4} ({OUT_MP4.stat().st_size/1e6:.2f} MB, {total_dur:.2f}s) in {time.time() - t0:.1f}s")

    qa_dir = WORK_DIR / "qa_frames_v4"
    qa_dir.mkdir(exist_ok=True)
    mom_head = load_head_bank(RAW_HEADS).get("mom_concern")
    items = []
    for i, sc in enumerate(scenes):
        base = load_scene_base(sc["shot"])
        im = render_frame_full(sc, sc["dur"] * 0.56, base, mom_head)
        im.save(qa_dir / f"s{sc['shot']:02d}.png")
        st_s = start_frames[i] / float(FPS)
        items.append((f"S{sc['shot']:02d} {st_s:.1f}-{st_s+sc['dur']:.1f}s", im))
    make_contact_sheet(items[:12], WORK_DIR / "our_contact_sheet_v4_1.png", cols=4)
    make_contact_sheet(items[12:], WORK_DIR / "our_contact_sheet_v4_2.png", cols=4)
    print("[QA v4] Saved our_contact_sheet_v4_1.png, our_contact_sheet_v4_2.png, and qa_frames_v4/s01..s24.png")
    return 0


if __name__ == "__main__":
    sys.exit(main())
