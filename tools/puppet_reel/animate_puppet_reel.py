"""True 2.5D Multi-Pose Animated Paper-Puppet Renderer (`1080x1920 @ 30fps`, `CRF 16`).

Combines 6 simultaneous real puppet animations inside EVERY scene:
  1. Body-Registered Multi-Pose Limb & Expression Acting (`Pose A` <-> `Pose B` keyed cleanly from #00FF00
     sprite sheets at identical torso/floor scale) synced directly to spoken word timestamps with snappy
     squash-and-stretch brass-hinge pops!
  2. Marionette Walk-In Entrance Stride (3-step walking bob + waddle tilt onto center stage)!
  3. Audio-Reactive Talking Bounce, Syllable Chest Pulse & Micro-Breathing from `voice_track.wav` RMS!
  4. Continuous Marionette Pendulum Swing (`+-2.3 deg`)!
  5. Live Moving Marionette Control Strings descending behind the puppet's head & shoulders!
  6. Grounded Stage-Floor Contact Shadow + Offset Cardstock Drop-Shadow over a 3D Counter-Parallax Stage!

Usage:
    python tools/puppet_reel/animate_puppet_reel.py --work-dir <dir> [--page page2] [--no-send]
"""
from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import time
import wave
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import requests
from dotenv import load_dotenv
from PIL import Image, ImageDraw, ImageFilter

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.puppet_reel.slice_render_send import (  # noqa: E402
    FPS, H, TR, W, chunk_words, clean_word, cover, draw_flecks,
    make_badge, make_bubble, scroll, torn, torn_strip, whip,
)

# Precompute subtle 1080p cold-pressed paper tooth & theater spotlight vignette
_RNG = np.random.default_rng(42)
_GRAIN = _RNG.normal(0.0, 2.2, (H, W, 1)).astype(np.float32)
_YY = np.linspace(-1.0, 1.0, H, dtype=np.float32)[:, None]
_XX = np.linspace(-1.0, 1.0, W, dtype=np.float32)[None, :]
_VIG = (1.0 - 0.16 * np.clip((_XX * _XX * 0.88 + _YY * _YY * 0.65) ** 1.35, 0.0, 1.0))[..., None]


def _key_raw_rgba_array(rgb_crop: Image.Image) -> np.ndarray:
    """Key out #00FF00 chroma green into an uncropped (H, W, 4) uint8 RGBA array with zero green spill."""
    arr = np.asarray(rgb_crop.convert("RGB"), dtype=np.float32)
    r, g, b = arr[..., 0], arr[..., 1], arr[..., 2]
    max_rb = np.maximum(r, b)
    green_excess = g - max_rb
    green_sat = green_excess / (g + 1.0)

    # Smooth anti-aliased alpha ramp between pure chroma green and cream-white die-cut paper edge
    score = np.minimum((green_excess - 22.0) / 34.0, (green_sat - 0.14) / 0.18)
    bg_weight = np.clip(score, 0.0, 1.0)
    alpha = ((1.0 - bg_weight) * 255.0).astype(np.uint8)

    # Despill semi-transparent outer 1-2px fringe so zero green halo ever appears on the cream border
    fringe = (alpha > 6) & (alpha < 248)
    if np.any(fringe):
        arr = arr.copy()
        arr[fringe, 1] = np.minimum(arr[fringe, 1], np.maximum(arr[fringe, 0], arr[fringe, 2]) + 4.0)

    return np.dstack([np.clip(arr, 0, 255).astype(np.uint8), alpha])


def key_chroma_green_to_rgba(rgb_crop: Image.Image) -> Image.Image:
    """Cleanly key out #00FF00 chroma green while preserving the puppet's cream-white die-cut border."""
    rgba = _key_raw_rgba_array(rgb_crop)
    alpha = rgba[..., 3]
    ys, xs = np.where(alpha > 20)
    if len(xs) < 50 or len(ys) < 50:
        return Image.fromarray(rgba, "RGBA")

    pad = 10
    x0, x1 = max(0, int(xs.min()) - pad), min(alpha.shape[1], int(xs.max()) + pad + 1)
    y0, y1 = max(0, int(ys.min()) - pad), min(alpha.shape[0], int(ys.max()) + pad + 1)
    out = Image.fromarray(rgba[y0:y1, x0:x1], "RGBA")
    out.putalpha(out.getchannel("A").filter(ImageFilter.GaussianBlur(0.6)))
    return out


def _torso_center_x(alpha: np.ndarray, y0: int, y1: int) -> int:
    """Estimate horizontal spine center X from central torso/hip mass so raised bats/arms don't shift body X."""
    ys, xs = np.where(alpha > 128)
    if len(xs) < 30:
        return alpha.shape[1] // 2
    h_span = max(1, y1 - y0)
    band_lo = y0 + int(h_span * 0.28)
    band_hi = y0 + int(h_span * 0.82)
    mask = (ys >= band_lo) & (ys <= band_hi)
    band_xs = xs[mask] if np.any(mask) else xs
    return int(round(float(np.median(band_xs))))


def extract_two_poses(sheet_path: Path, out_dir: Path, sprite_id: str) -> tuple[Path, Path]:
    """Split a 16:9 side-by-side #00FF00 sprite sheet into Pose A & Pose B registered onto a SHARED canvas size
    and torso spine center, so switching Pose A <-> Pose B keeps body size and shoe level 100% locked!
    """
    im = Image.open(sheet_path).convert("RGB")
    arr = np.asarray(im, dtype=np.float32)
    w, h = im.width, im.height

    # Split down the purest green column near X=50% (tie-breaking toward exact center so arms are never clipped)
    x_lo, x_hi = int(w * 0.36), int(w * 0.64)
    g_excess = arr[:, x_lo:x_hi, 1] - np.maximum(arr[:, x_lo:x_hi, 0], arr[:, x_lo:x_hi, 2])
    non_green_penalty = (g_excess < 45.0).sum(axis=0).astype(np.float32)
    center_bias = np.abs(np.arange(x_lo, x_hi, dtype=np.float32) - (w * 0.5)) * 0.025
    split_x = x_lo + int(np.argmin(non_green_penalty + center_bias))

    rgba_a = _key_raw_rgba_array(im.crop((0, 0, split_x, h)))
    rgba_b = _key_raw_rgba_array(im.crop((split_x, 0, w, h)))

    ys_a, xs_a = np.where(rgba_a[..., 3] > 24)
    ys_b, xs_b = np.where(rgba_b[..., 3] > 24)
    if len(xs_a) < 50 or len(xs_b) < 50:
        pa = key_chroma_green_to_rgba(im.crop((0, 0, split_x, h)))
        pb = key_chroma_green_to_rgba(im.crop((split_x, 0, w, h)))
        pa_p, pb_p = out_dir / f"{sprite_id}_A.png", out_dir / f"{sprite_id}_B.png"
        pa.save(pa_p)
        pb.save(pb_p)
        return pa_p, pb_p

    pad = 12
    # Shared vertical span keeps both poses at identical native body scale and floor line!
    y0 = max(0, min(int(ys_a.min()), int(ys_b.min())) - pad)
    y1 = min(h, max(int(ys_a.max()), int(ys_b.max())) + pad + 1)
    canvas_h = y1 - y0

    cx_a = _torso_center_x(rgba_a[..., 3], int(ys_a.min()), int(ys_a.max()))
    cx_b = _torso_center_x(rgba_b[..., 3], int(ys_b.min()), int(ys_b.max()))

    half_w_a = max(cx_a - int(xs_a.min()), int(xs_a.max()) - cx_a) + pad
    half_w_b = max(cx_b - int(xs_b.min()), int(xs_b.max()) - cx_b) + pad
    half_w = max(half_w_a, half_w_b)
    canvas_w = half_w * 2 + 2

    def _place_centered(rgba_src: np.ndarray, cx: int) -> Image.Image:
        canv = np.zeros((canvas_h, canvas_w, 4), dtype=np.uint8)
        src_slice = rgba_src[y0:y1, :]
        sw = src_slice.shape[1]
        dx = half_w - cx
        src_x0 = max(0, -dx)
        dst_x0 = max(0, dx)
        copy_w = min(sw - src_x0, canvas_w - dst_x0)
        if copy_w > 0:
            canv[:, dst_x0 : dst_x0 + copy_w, :] = src_slice[:, src_x0 : src_x0 + copy_w, :]
        out_im = Image.fromarray(canv, "RGBA")
        out_im.putalpha(out_im.getchannel("A").filter(ImageFilter.GaussianBlur(0.6)))
        return out_im

    pose_a = _place_centered(rgba_a, cx_a)
    pose_b = _place_centered(rgba_b, cx_b)

    pa_path = out_dir / f"{sprite_id}_A.png"
    pb_path = out_dir / f"{sprite_id}_B.png"
    pose_a.save(pa_path)
    pose_b.save(pb_path)
    return pa_path, pb_path


def compute_audio_envelope(wav_path: Path, fps: int = FPS) -> list[float]:
    """Compute normalized [0.0..1.0] per-frame voice loudness envelope for audio-reactive puppet talking bounce."""
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        nch = wf.getnchannels()
        pcm = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
    if nch > 1:
        pcm = pcm.reshape(-1, nch).mean(axis=1)
    samples_per_frame = max(1, int(round(sr / float(fps))))
    n_frames = int(math.ceil(len(pcm) / samples_per_frame)) + 15
    rms = np.zeros(n_frames, dtype=np.float32)
    for i in range(n_frames):
        sl = pcm[i * samples_per_frame : (i + 1) * samples_per_frame]
        if len(sl):
            rms[i] = float(np.sqrt(np.mean(sl * sl) + 1e-10))
    p92 = float(np.percentile(rms[rms > 0.002], 92)) if np.any(rms > 0.002) else 0.15
    norm = np.clip((rms - 0.008) / max(p92, 0.05), 0.0, 1.0)
    kernel = np.array([0.25, 0.50, 0.25], dtype=np.float32)
    smooth_env = np.convolve(norm, kernel, mode="same")
    return [round(float(x), 4) for x in smooth_env]


def _scale_puppet_to_stage(im_rgba: Image.Image, target_h: int = 930, max_w: int = 920) -> Image.Image:
    s = min(target_h / max(im_rgba.height, 1), max_w / max(im_rgba.width, 1))
    nw, nh = max(1, int(round(im_rgba.width * s))), max(1, int(round(im_rgba.height * s)))
    return im_rgba.resize((nw, nh), Image.LANCZOS)


def _make_drop_shadow(im_rgba: Image.Image) -> Image.Image:
    alpha = im_rgba.getchannel("A").point(lambda a: int(a * 0.45)).filter(ImageFilter.GaussianBlur(13))
    sh = Image.new("RGBA", im_rgba.size, (10, 8, 16, 0))
    sh.putalpha(alpha)
    return sh


def _make_floor_contact_shadow(width: int = 340, height: int = 54) -> Image.Image:
    im = Image.new("RGBA", (width, height), (8, 7, 14, 0))
    d = ImageDraw.Draw(im)
    d.ellipse([24, 10, width - 24, height - 10], fill=(8, 7, 14, 138))
    return im.filter(ImageFilter.GaussianBlur(11))


_FLOOR_SHADOW_BASE = _make_floor_contact_shadow()


def _build_pose_switch_times(words: list, dur: float) -> list[float]:
    """Derive crisp Pose A <-> Pose B brass-hinge switch timestamps directly from spoken word accents!"""
    switches: list[float] = []
    if words and len(words) >= 3:
        # Snap pose on every 2nd spoken word (skipping switches closer than 0.52s so acting reads cleanly)
        for idx in range(1, len(words)):
            wt = float(words[idx][0])
            if 0.32 <= wt <= dur - 0.22:
                if not switches or (wt - switches[-1]) >= 0.55:
                    if idx % 2 == 1 or idx == len(words) - 1:
                        switches.append(round(wt, 3))
    if len(switches) < 2:
        n_sw = 3 if dur < 2.8 else 4
        switches = [round(dur * (k / (n_sw + 0.4)), 3) for k in range(1, n_sw + 1)]
    return switches


def _select_pose_and_pop(t: float, dur: float, words: list, scene_idx: int) -> tuple[int, float, float]:
    """Word-synced multi-pose choreography (`Pose A` <-> `Pose B`) with 3-frame squash-and-stretch hinge pop!"""
    switch_times = _build_pose_switch_times(words, dur)
    pose = 0
    dt_since_switch = 999.0
    for st in switch_times:
        if t >= st:
            pose = 1 - pose
            dt_since_switch = t - st

    # Ensure climax half of each beat lands on Pose B (the expressive action/emotion pose) at least once
    if switch_times and t >= switch_times[-1] and len(switch_times) % 2 == 0:
        pose = 1

    # 3-frame tactile paper-joint squash & stretch impulse when rivets snap to a new pose
    if dt_since_switch < 0.042:
        sx, sy = 1.048, 0.954
    elif dt_since_switch < 0.088:
        sx, sy = 0.976, 1.034
    elif dt_since_switch < 0.125:
        sx, sy = 1.008, 0.994
    else:
        sx, sy = 1.0, 1.0
    return pose, sx, sy


def render_animated_frame(
    stage_big: Image.Image,
    poses: list[tuple[Image.Image, Image.Image]],
    sc: dict,
    t: float,
    dur: float,
    voice_amp: float,
    scene_idx: int,
    s_rgb,
    s_mask,
    bub_im,
    bcache: dict,
) -> Image.Image:
    p = min(1.0, t / max(dur, 0.01))
    ease_p = 1.0 - (1.0 - p) * (1.0 - p)

    # 1. 3D Counter-Parallax Diorama Stage (gentle horizontal pan + cinematic push-in)
    pan_dir = 1.0 if (scene_idx % 2 == 0) else -1.0
    z_bg = 1.045 + 0.042 * ease_p
    cw, ch = stage_big.width / z_bg, stage_big.height / z_bg
    cx = (stage_big.width / 2.0) + pan_dir * (p - 0.5) * 38.0
    cy = stage_big.height / 2.0
    bx0 = max(0.0, min(stage_big.width - cw, cx - cw / 2.0))
    by0 = max(0.0, min(stage_big.height - ch, cy - ch / 2.0))
    bg = stage_big.resize((W, H), Image.BICUBIC, box=(bx0, by0, bx0 + cw, by0 + ch))

    # 2. Word-synced Pose A <-> Pose B + Marionette Walk-In Stride + Voice-Reactive Talking Bounce!
    words = sc.get("words") or []
    pose_idx, pop_sx, pop_sy = _select_pose_and_pop(t, dur, words, scene_idx)
    pup_rgba, sh_rgba = poses[pose_idx]

    # Marionette walk-in stride during first 0.46s on stage changes (3-step puppet waddle!)
    do_walk = bool(sc.get("enter_walk", True))
    if do_walk and t < 0.46:
        u_w = t / 0.46
        rem = (1.0 - u_w) ** 1.85
        walk_x = -pan_dir * rem * 82.0
        walk_bob = rem * 18.0 * abs(math.sin(t * 21.0))
        walk_tilt = rem * 4.0 * math.sin(t * 21.0)
    else:
        walk_x, walk_bob, walk_tilt = 0.0, 0.0, 0.0

    # Audio-reactive syllable talking bounce + rhythmic chest breathing + marionette pendulum sway
    talk_bounce = voice_amp * 16.0 * (0.62 + 0.38 * abs(math.sin(t * 17.5)))
    breath_scale = 1.0 + 0.012 * math.sin(t * 4.6) + 0.020 * voice_amp
    sway_deg = (
        2.1 * math.sin(t * 3.3 + scene_idx * 1.1)
        + 1.5 * voice_amp * math.sin(t * 12.0)
        + walk_tilt
    )

    cur_w = max(1, int(round(pup_rgba.width * breath_scale * pop_sx)))
    cur_h = max(1, int(round(pup_rgba.height * breath_scale * pop_sy)))
    pup_cur = pup_rgba.resize((cur_w, cur_h), Image.BICUBIC).rotate(sway_deg, resample=Image.BICUBIC, expand=True)
    sh_cur = sh_rgba.resize((cur_w, cur_h), Image.BILINEAR).rotate(sway_deg, resample=Image.BILINEAR, expand=True)

    center_x = W / 2.0 + walk_x - pan_dir * (p - 0.5) * 18.0
    foot_ground_y = int(H * 0.785)
    hop_up = int(round(talk_bounce + walk_bob))
    px = int(round(center_x - pup_cur.width / 2.0))
    py = foot_ground_y - hop_up - pup_cur.height

    # 3. Grounded elliptical stage-floor contact shadow (reacts to puppet hop height!)
    sh_scale = max(0.76, 1.0 - hop_up / 140.0)
    fsw = max(1, int(_FLOOR_SHADOW_BASE.width * sh_scale))
    fsh = max(1, int(_FLOOR_SHADOW_BASE.height * sh_scale))
    f_sh = _FLOOR_SHADOW_BASE.resize((fsw, fsh), Image.BILINEAR)
    bg.paste(f_sh.convert("RGB"), (int(center_x - fsw / 2), foot_ground_y - int(fsh * 0.62)), f_sh.getchannel("A"))

    # 4. Live moving marionette control strings drawn BEFORE puppet so strings tuck cleanly behind head & shoulders!
    d_bg = ImageDraw.Draw(bg)
    sway_px = int(sway_deg * 5.2)
    shoulder_span = int(min(cur_w, 520) * 0.22)
    left_sh_x = int(center_x - shoulder_span + sway_px)
    right_sh_x = int(center_x + shoulder_span + sway_px)
    head_x = int(center_x + sway_px * 1.25)
    sh_attach_y = py + int(pup_cur.height * 0.36)
    head_attach_y = py + int(pup_cur.height * 0.16)

    for sx_top, sx_bot, sy_bot in [
        (left_sh_x - 12, left_sh_x, sh_attach_y),
        (head_x, head_x, head_attach_y),
        (right_sh_x + 12, right_sh_x, sh_attach_y),
    ]:
        d_bg.line([(sx_top + 2, 0), (sx_bot + 2, sy_bot)], fill=(18, 16, 24), width=2)
        d_bg.line([(sx_top, 0), (sx_bot, sy_bot)], fill=(238, 230, 212), width=2)

    # 5. Offset cardstock drop shadow + crisp foreground die-cut puppet!
    bg.paste(sh_cur.convert("RGB"), (px + 20, py + 22 + int(hop_up * 0.35)), sh_cur.getchannel("A"))
    bg.paste(pup_cur.convert("RGB"), (px, py), pup_cur.getchannel("A"))

    # 6. Top torn-paper summary strip + bottom navy karaoke badge + speech bubble
    k = min(1.0, t / 0.14)
    m = s_mask if k >= 0.999 else s_mask.point(lambda v: int(v * k))
    bg.paste(s_rgb, (int(W / 2 - s_rgb.width / 2), int(H * 0.195 - (1 - k) * 34 - s_rgb.height / 2)), m)

    chunks = chunk_words(words)
    ci = 0
    for j, ch_w in enumerate(chunks):
        if t >= ch_w[0][0] - 0.02:
            ci = j
    ch_w = chunks[ci]
    active = 0
    for j, w in enumerate(ch_w):
        nxt = ch_w[j + 1][0] if j + 1 < len(ch_w) else (chunks[ci + 1][0][0] if ci + 1 < len(chunks) else dur)
        if w[0] - 0.02 <= t < nxt:
            active = j
    labels = [clean_word(w[2]) for w in ch_w]
    b_rgb, b_mask = make_badge(labels, active, bcache)
    bg.paste(b_rgb, (int(W / 2 - b_rgb.width / 2), int(H * 0.78 - b_rgb.height / 2)), b_mask)

    if bub_im is not None and t >= 0.20:
        u = (t - 0.20) / 0.16
        sc_f = (1.0 if u > 2 else (0.6 + 0.55 * u if u < 1 else 1.15 - 0.15 * (u - 1))) * 0.9
        bim = bub_im if abs(sc_f - 1.0) <= 0.02 else bub_im.resize((max(1, int(bub_im.width * sc_f)), max(1, int(bub_im.height * sc_f))), Image.BILINEAR)
        bg.paste(bim.convert("RGB"), (int(W * 0.74 - bim.width / 2), int(H * 0.31 - bim.height / 2)), bim.getchannel("A"))
    return bg


def _prep_stage(stage_path: str) -> Image.Image:
    im = cover(Image.open(stage_path).convert("RGB"), W, H)
    im = im.filter(ImageFilter.GaussianBlur(1.3))
    arr = np.asarray(im, dtype=np.float32) * _VIG + _GRAIN
    im = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    return im.resize((int(W * 1.08), int(H * 1.08)), Image.LANCZOS)


def _prep_poses(pa_path: str, pb_path: str, scale_mult: float = 1.0) -> list[tuple[Image.Image, Image.Image]]:
    th = int(round(920 * scale_mult))
    mw = int(round(910 * scale_mult))
    pa = _scale_puppet_to_stage(Image.open(pa_path).convert("RGBA"), target_h=th, max_w=mw)
    pb = _scale_puppet_to_stage(Image.open(pb_path).convert("RGBA"), target_h=th, max_w=mw)
    return [(pa, _make_drop_shadow(pa)), (pb, _make_drop_shadow(pb))]


def render_animated_scene_worker(task: dict) -> str:
    i, sc, prev_sc = task["i"], task["sc"], task["prev_sc"]
    n, prev_n, g0 = task["n"], task["prev_n"], task["g0"]
    clips_dir = task["clips_dir"]
    env = task["env"]

    bcache: dict = {}
    stage_big = _prep_stage(sc["stage_path"])
    poses = _prep_poses(sc["pose_a_path"], sc["pose_b_path"], float(sc.get("scale", 1.0)))
    s_rgb, s_mask = torn_strip(sc["top_strip"])
    bub_txt = (sc.get("bubble") or "").strip().upper()
    bub_im = make_bubble(bub_txt) if bub_txt else None

    prev_last = None
    if i > 0 and prev_sc is not None:
        p_stage = _prep_stage(prev_sc["stage_path"])
        p_poses = _prep_poses(prev_sc["pose_a_path"], prev_sc["pose_b_path"], float(prev_sc.get("scale", 1.0)))
        ps_rgb, ps_mask = torn_strip(prev_sc["top_strip"])
        pb_txt = (prev_sc.get("bubble") or "").strip().upper()
        pb_im = make_bubble(pb_txt) if pb_txt else None
        p_amp = env[min(len(env) - 1, max(0, g0 - 1))]
        prev_last = render_animated_frame(
            p_stage, p_poses, prev_sc, (prev_n - 1) / FPS, prev_sc["dur"], p_amp, i - 1, ps_rgb, ps_mask, pb_im, bcache
        )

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
        amp = env[min(len(env) - 1, g0 + f)]
        fr = render_animated_frame(stage_big, poses, sc, t, dur, amp, i, s_rgb, s_mask, bub_im, bcache)
        if i > 0 and f < TR and prev_last is not None:
            p = (f + 1) / (TR + 1)
            kind = (i - 1) % 3
            fr = whip(prev_last, fr, p) if kind == 0 else torn(prev_last, fr, p, i) if kind == 1 else scroll(prev_last, fr, p)
        fr = draw_flecks(fr, (g0 + f) / FPS)
        ff.stdin.write(fr.tobytes())
    ff.stdin.close()
    if ff.wait() != 0:
        raise RuntimeError(f"ffmpeg failed on animated scene {i}")
    return out_clip


def main(argv=None) -> int:
    t0 = time.time()
    load_dotenv(REPO_ROOT / ".env")
    ap = argparse.ArgumentParser(description="Render 2.5D multi-pose animated paper-puppet reel.")
    ap.add_argument("--work-dir", required=True)
    ap.add_argument("--page", default="page2")
    ap.add_argument("--no-send", action="store_true")
    args = ap.parse_args(argv)

    work_dir = Path(args.work_dir).resolve()
    spec = json.loads((work_dir / "anim_spec.json").read_text(encoding="utf-8"))
    tl = json.loads((work_dir / "timeline.json").read_text(encoding="utf-8"))
    scenes = tl["scenes"]

    cutouts_dir = work_dir / "cutouts"
    clips_dir = work_dir / "clips"
    cutouts_dir.mkdir(parents=True, exist_ok=True)
    clips_dir.mkdir(parents=True, exist_ok=True)

    # 1. Key out all 2-pose chroma-green sprite sheets into shared-canvas RGBA Pose A & Pose B PNGs
    pose_map: dict[str, tuple[str, str]] = {}
    for sp in spec["sprites"]:
        sid = sp["id"]
        sheet = work_dir / "sprites" / f"{sid}.jpg"
        pa, pb = extract_two_poses(sheet, cutouts_dir, sid)
        pose_map[sid] = (str(pa), str(pb))
        print(f"KEYED SPRITE {sid}: PoseA={Image.open(pa).size} PoseB={Image.open(pb).size}")

    stage_map = {st["id"]: str(work_dir / "stages" / f"{st['id']}.jpg") for st in spec["stages"]}
    scene_bindings = spec["scene_bindings"]
    prev_stage_id = ""
    for idx, sc in enumerate(scenes):
        b = scene_bindings[min(idx, len(scene_bindings) - 1)]
        st_id = b["stage"]
        sc["stage_path"] = stage_map[st_id]
        pa, pb = pose_map[b["sprite"]]
        if b.get("swap_poses"):
            pa, pb = pb, pa
        sc["pose_a_path"], sc["pose_b_path"] = pa, pb
        sc["scale"] = float(b.get("scale", 1.0))
        # Walk onto stage whenever the backdrop changes (or on scene 0), stay planted when zooming in on same stage!
        sc["enter_walk"] = bool(b.get("enter_walk", st_id != prev_stage_id))
        prev_stage_id = st_id

    # 2. Extract per-frame RMS voice envelope from voice_track.wav
    wav_path = work_dir / "voice_track.wav"
    env = compute_audio_envelope(wav_path, fps=FPS)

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
            "g0": start_frames[i], "clips_dir": str(clips_dir), "env": env,
        }
        for i, sc in enumerate(scenes)
    ]

    workers = min(8, os.cpu_count() or 4)
    with ProcessPoolExecutor(max_workers=workers) as ex:
        seg_files = list(ex.map(render_animated_scene_worker, tasks))

    concat_txt = clips_dir / "concat.txt"
    concat_txt.write_text("\n".join(f"file '{sf}'" for sf in seg_files) + "\n", encoding="utf-8")

    out_mp4 = work_dir / "final_puppet_reel.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(concat_txt),
         "-i", str(wav_path),
         "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", str(out_mp4)],
        check=True,
    )
    total_dur = sum(frame_counts) / float(FPS)
    print(f"ANIMATED MARIONETTE RENDER DONE ({total_dur:.1f}s) in {time.time() - t0:.1f}s -> {out_mp4}")

    qa_jpg = work_dir / "qa_strip.jpg"
    tot_f = sum(frame_counts)
    picks = [max(12, int(tot_f * r)) for r in (0.07, 0.23, 0.41, 0.59, 0.77, 0.91)]
    sel = "+".join(f"eq(n\\,{p})" for p in picks)
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", str(out_mp4),
         "-vf", f"select='{sel}',scale=360:640,tile=6x1", "-frames:v", "1", "-fps_mode", "vfr", str(qa_jpg)],
        check=True,
    )

    if not args.no_send:
        token = os.environ["TELEGRAM_BOT_TOKEN"]
        chat_id = os.environ["TELEGRAM_USER_ID"]
        cap = f"🎭 ANIMATED LIKENESS MARIONETTE — {spec['cricketer_name']}\n{total_dur:.1f}s • Multi-Pose + Voice-Synced Strings & Parallax"
        with open(out_mp4, "rb") as f:
            r = requests.post(
                f"https://api.telegram.org/bot{token}/sendVideo",
                data={"chat_id": chat_id, "caption": cap, "supports_streaming": "true",
                      "width": 1080, "height": 1920, "duration": int(round(total_dur))},
                files={"video": ("animated_puppet_reel.mp4", f, "video/mp4")},
                timeout=240,
            )
        print("TELEGRAM:", r.status_code, r.json().get("ok"), r.json().get("description", ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
