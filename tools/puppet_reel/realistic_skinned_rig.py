"""Cinema-Grade Realistic 2D Skinned-Mesh Skeletal Character & Scene Animator (`1080x1920 @ 30fps`).

Combines:
  - Photorealistic / Cinematic Stylized-Realism Cricketer `A-Pose` Rigging (`#00FF00` chroma-keyed + color-decontaminated)
  - Volume-Preserving Orthogonal Dual-Bone Field Skinning (`cv2.remap`) for smooth 30fps shoulder, elbow, hip, and knee motion
    with ZERO robotic circle seams and ZERO candy-wrapper joint pinching!
  - Live 30fps Facial Mesh Animation on the real portrait face:
      * Voice-reactive lower-jaw & lip-sync opening
      * Periodic smooth upper-eyelid blinks
      * Subtle 2.5D perspective head pitch/tilt & glistening tear streaks
  - High-craft shaded Kashmir-willow cricket bat, gleaming Golden World Cup Trophy, spinning red leather ball + spark burst,
    sleek broadcast glassmorphism counting scoreboards (`40* -> 90`, `1 -> 50`), golden championship reveal plaque,
    white torn-paper red/black captions, torn-paper page wipes, and warm emotional piano + cello strings BGM!

Usage:
    python tools/puppet_reel/realistic_skinned_rig.py --work-dir <timeline_dir> --assets-dir <real_assets_dir> [--preview-only] [--no-send]
"""
from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import requests
from dotenv import load_dotenv
from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.puppet_reel.animate_puppet_reel import compute_audio_envelope  # noqa: E402
from tools.puppet_reel.render_storybook_reel import synthesize_emotional_bgm  # noqa: E402
from tools.puppet_reel.slice_render_send import FPS, H, W, chunk_words, clean_word, cover  # noqa: E402

TRANS_FRAMES = 10


# ============================================================================
# 1. BROADCAST CHROMA-GREEN KEYING & ANATOMICAL A-POSE SEGMENTATION
# ============================================================================
def _bilinear_remap_rgba(src: np.ndarray, mx: np.ndarray, my: np.ndarray) -> np.ndarray:
    """Fast vectorized 4-channel RGBA bilinear image warp in pure NumPy (zero OpenCV dependency)."""
    sh, sw = src.shape[:2]
    valid = (mx >= 0.0) & (mx < sw - 1.001) & (my >= 0.0) & (my < sh - 1.001)
    x0 = np.clip(np.floor(mx).astype(np.int32), 0, max(0, sw - 2))
    y0 = np.clip(np.floor(my).astype(np.int32), 0, max(0, sh - 2))
    fx = (mx - x0)[..., None].astype(np.float32)
    fy = (my - y0)[..., None].astype(np.float32)
    c00 = src[y0, x0].astype(np.float32)
    c10 = src[y0, x0 + 1].astype(np.float32)
    c01 = src[y0 + 1, x0].astype(np.float32)
    c11 = src[y0 + 1, x0 + 1].astype(np.float32)
    out = (c00 * (1.0 - fx) + c10 * fx) * (1.0 - fy) + (c01 * (1.0 - fx) + c11 * fx) * fy
    res = np.clip(out, 0, 255).astype(np.uint8)
    res[~valid] = 0
    return res


def _resize_rgba(arr: np.ndarray, nw: int, nh: int) -> np.ndarray:
    return np.array(Image.fromarray(arr, "RGBA").resize((max(1, nw), max(1, nh)), Image.BILINEAR), copy=True)


def key_realistic_rgba(im_rgb: Image.Image) -> np.ndarray:
    """Broadcast-grade #00FF00 chroma key + green-spill decontamination + largest-component cleanup."""
    arr = np.asarray(im_rgb.convert("RGB"), dtype=np.float32)
    r, g, b = arr[..., 0], arr[..., 1], arr[..., 2]
    max_rb = np.maximum(r, b)
    green_excess = g - max_rb
    green_sat = green_excess / (g + 1.0)

    # Adaptive background green detection (handles both pure #00FF00 and pastel studio chroma green!)
    border_g = float(np.median(g[:20, :]))
    border_ex = float(np.median(green_excess[:20, :]))
    ex_lo = max(14.0, min(26.0, border_ex * 0.22))
    ex_span = max(20.0, min(42.0, border_ex * 0.38))

    score = np.minimum((green_excess - ex_lo) / ex_span, (green_sat - 0.10) / 0.18)
    bg_weight = np.clip(score, 0.0, 1.0)
    alpha = ((1.0 - bg_weight) * 255.0).astype(np.uint8)

    # Clean any tiny outer border noise while preserving full character silhouette
    alpha[:8, :] = 0
    alpha[-8:, :] = 0
    alpha[:, :8] = 0
    alpha[:, -8:] = 0

    # Edge color decontamination (zero green halo on dark hair, skin, or blue sleeves!)
    spill = (alpha > 4) & (green_excess > 3.0)
    if np.any(spill):
        arr = arr.copy()
        arr[spill, 1] = np.minimum(arr[spill, 1], 0.55 * arr[spill, 0] + 0.45 * arr[spill, 2] + 4.0)

    alpha_smooth = np.asarray(Image.fromarray(alpha, "L").filter(ImageFilter.GaussianBlur(0.65)))
    ys, xs = np.where(alpha_smooth > 28)
    pad = 24
    y0, y1 = max(0, int(ys.min()) - pad), min(alpha.shape[0], int(ys.max()) + pad + 1)
    x0, x1 = max(0, int(xs.min()) - pad), min(alpha.shape[1], int(xs.max()) + pad + 1)
    return np.dstack([np.clip(arr[y0:y1, x0:x1], 0, 255).astype(np.uint8), alpha_smooth[y0:y1, x0:x1]])


def _find_horizontal_runs(row_mask: np.ndarray, min_len: int = 8) -> list[tuple[int, int]]:
    runs = []
    in_run = False
    s = 0
    for i, val in enumerate(row_mask):
        if val and not in_run:
            s = i
            in_run = True
        elif not val and in_run:
            if i - s >= min_len:
                runs.append((s, i - 1))
            in_run = False
    if in_run and len(row_mask) - s >= min_len:
        runs.append((s, len(row_mask) - 1))
    return runs


def _keep_seed_component(mask_float: np.ndarray, fg_bool: np.ndarray, seed_xy: np.ndarray) -> np.ndarray:
    """Keep ONLY the connected foreground component attached to `seed_xy` (100% eliminates hip/trouser bleed!)."""
    active = (mask_float > 0.05) & fg_bool
    h, w = active.shape
    # Downsample 4x for sub-millisecond Python flood-fill, then upsample mask!
    ds = 4
    small = active[::ds, ::ds]
    sh, sw = small.shape
    sx = int(np.clip(round(float(seed_xy[0]) / ds), 0, sw - 1))
    sy = int(np.clip(round(float(seed_xy[1]) / ds), 0, sh - 1))
    # Snap seed to nearest active pixel if needed
    if not small[sy, sx]:
        ay, ax = np.where(small)
        if len(ax) == 0:
            return mask_float
        idx = int(np.argmin((ax - sx) ** 2 + (ay - sy) ** 2))
        sx, sy = int(ax[idx]), int(ay[idx])
    vis = np.zeros_like(small, dtype=bool)
    stack = [(sy, sx)]
    vis[sy, sx] = True
    while stack:
        cy, cx = stack.pop()
        for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1),
                       (cy - 1, cx - 1), (cy - 1, cx + 1), (cy + 1, cx - 1), (cy + 1, cx + 1)):
            if 0 <= ny < sh and 0 <= nx < sw and small[ny, nx] and not vis[ny, nx]:
                vis[ny, nx] = True
                stack.append((ny, nx))
    comp_pil = Image.fromarray((vis.astype(np.uint8) * 255), "L").resize((w, h), Image.BILINEAR)
    comp_gate = np.asarray(comp_pil, dtype=np.float32) / 255.0
    return mask_float * comp_gate


def build_skinned_rig(img_path: Path, target_char_h: int = 1140) -> dict:
    """Segment a realistic `#00FF00` A-pose cricketer into 6 smoothly-skinned RGBA anatomical layers."""
    rgba_raw = key_realistic_rgba(Image.open(img_path))
    scale = target_char_h / max(1, rgba_raw.shape[0])
    nw = max(1, int(round(rgba_raw.shape[1] * scale)))
    nh = target_char_h
    rgba = np.asarray(Image.fromarray(rgba_raw, "RGBA").resize((nw, nh), Image.LANCZOS))
    alpha = rgba[..., 3]
    fg = alpha > 40
    hc, wc = nh, nw
    xc = wc // 2

    # 1. Locate Neck Y (narrowest horizontal width between 11%..23% height)
    y_n0, y_n1 = int(hc * 0.11), int(hc * 0.23)
    widths = np.array([fg[y, :].sum() for y in range(y_n0, y_n1)])
    neck_y = y_n0 + int(np.argmin(widths))
    neck_xs = np.where(fg[neck_y, :])[0]
    neck_x = int(np.median(neck_xs)) if len(neck_xs) else xc

    # 2. Locate Crotch Y (where legs split into 2 runs between 46%..72% height)
    crotch_y = int(hc * 0.54)
    for y in range(int(hc * 0.46), int(hc * 0.72)):
        runs = _find_horizontal_runs(fg[y, int(wc * 0.24) : int(wc * 0.76)], min_len=12)
        if len(runs) >= 2:
            crotch_y = y
            break

    # 3. Exact Armpit X Detector from mid-ribcage rows (above hips, below armpits!)
    y_band0 = min(hc - 2, neck_y + int((crotch_y - neck_y) * 0.36))
    y_band1 = max(y_band0 + 4, neck_y + int((crotch_y - neck_y) * 0.72))
    # Find central torso run on each ribcage row so detached A-pose forearms never widen armpit_x!
    rib_lefts, rib_rights = [], []
    for ry in range(y_band0, y_band1, 4):
        runs = _find_horizontal_runs(fg[ry, :], min_len=15)
        if runs:
            tr = min(runs, key=lambda r: abs(0.5 * (r[0] + r[1]) - neck_x))
            rib_lefts.append(tr[0])
            rib_rights.append(tr[1])
    if rib_lefts:
        armpit_xL = float(np.percentile(rib_lefts, 75))
        armpit_xR = float(np.percentile(rib_rights, 25))
    else:
        armpit_xL = float(neck_x - wc * 0.12)
        armpit_xR = float(neck_x + wc * 0.12)

    torso_hw = max(50.0, 0.5 * (armpit_xR - armpit_xL))
    sh_y = float(neck_y + (crotch_y - neck_y) * 0.19)
    r_ball = max(24.0, torso_hw * 0.23)
    sh_L = np.array([armpit_xL + r_ball * 0.22, sh_y], dtype=np.float32)
    sh_R = np.array([armpit_xR - r_ball * 0.22, sh_y], dtype=np.float32)

    yy, xx = np.mgrid[0:hc, 0:wc].astype(np.float32)

    # Head mask confined tightly above collar
    head_w = 1.0 - np.clip((yy - (neck_y + 6.0)) / 9.0, 0.0, 1.0)
    head_x_gate = 1.0 - np.clip((np.abs(xx - neck_x) - torso_hw * 0.68) / 12.0, 0.0, 1.0)
    head_mask = head_w * head_x_gate

    # Clean Ball-and-Socket Arm Masks (strictly outside chest logos/collar, zero rest-arm ghost outline!)
    upper_zone = 1.0 - np.clip((yy - (crotch_y - 18.0)) / 14.0, 0.0, 1.0)
    dist_shL = np.sqrt((xx - sh_L[0]) ** 2 + (yy - sh_L[1]) ** 2)
    ball_L = (1.0 - np.clip((dist_shL - r_ball) / 5.0, 0.0, 1.0)) * np.clip(((armpit_xL + 14.0) - xx) / 6.0, 0.0, 1.0)
    cut_L = np.where(yy < sh_y, sh_L[0] - np.sqrt(np.maximum(0.0, r_ball ** 2 - (yy - sh_y) ** 2)) * 0.45, armpit_xL)
    outer_L_raw = np.clip((cut_L - xx) / 4.0, 0.0, 1.0) * np.clip((yy - (neck_y - 30.0)) / 10.0, 0.0, 1.0)
    outer_L_comp = _keep_seed_component(outer_L_raw, fg, np.array([armpit_xL - 20.0, sh_y + 10.0]))
    # Ensure 100% full mask outside armpit in upper zone so zero 1px rest-arm fringe ever remains on torso!
    outer_L = np.maximum(outer_L_comp, np.clip(((armpit_xL - 4.0) - xx) / 3.0, 0.0, 1.0) * upper_zone)
    armL_plane = np.maximum(ball_L, outer_L_comp)

    dist_shR = np.sqrt((xx - sh_R[0]) ** 2 + (yy - sh_R[1]) ** 2)
    ball_R = (1.0 - np.clip((dist_shR - r_ball) / 5.0, 0.0, 1.0)) * np.clip((xx - (armpit_xR - 14.0)) / 6.0, 0.0, 1.0)
    cut_R = np.where(yy < sh_y, sh_R[0] + np.sqrt(np.maximum(0.0, r_ball ** 2 - (yy - sh_y) ** 2)) * 0.45, armpit_xR)
    outer_R_raw = np.clip((xx - cut_R) / 4.0, 0.0, 1.0) * np.clip((yy - (neck_y - 30.0)) / 10.0, 0.0, 1.0)
    outer_R_comp = _keep_seed_component(outer_R_raw, fg, np.array([armpit_xR + 20.0, sh_y + 10.0]))
    outer_R = np.maximum(outer_R_comp, np.clip((xx - (armpit_xR + 4.0)) / 3.0, 0.0, 1.0) * upper_zone)
    armR_plane = np.maximum(ball_R, outer_R_comp)

    # Legs mask below crotch_y - 12 (excluding outer arms)
    leg_y_gate = np.clip((yy - (crotch_y - 10.0)) / 12.0, 0.0, 1.0) * (1.0 - outer_L) * (1.0 - outer_R)
    legL_mask = leg_y_gate * np.clip((neck_x - xx) / 7.0 + 0.5, 0.0, 1.0)
    legR_mask = leg_y_gate * np.clip((xx - neck_x) / 7.0 + 0.5, 0.0, 1.0)

    # Torso retains full circular deltoid ball under the rotating arm cap -> seamless 360-deg ball joint!
    torso_mask = np.clip(
        1.0
        - np.clip((head_mask - 0.55) * 2.0, 0.0, 1.0)
        - outer_L
        - outer_R
        - np.clip((leg_y_gate - 0.50) * 2.0, 0.0, 1.0),
        0.0,
        1.0,
    )

    def _layer(m: np.ndarray) -> np.ndarray:
        out = rgba.copy()
        out[..., 3] = np.clip(alpha.astype(np.float32) * m, 0, 255).astype(np.uint8)
        return out

    armL_rgba = _layer(armL_plane)
    armR_rgba = _layer(armR_plane)
    legL_rgba = _layer(legL_mask)
    legR_rgba = _layer(legR_mask)
    head_rgba = _layer(head_mask)
    torso_rgba = _layer(torso_mask)

    def _trace_limb_joints(limb_a: np.ndarray, root_pt: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        pts_y, pts_x = np.where(limb_a > 64)
        if len(pts_x) < 40:
            return root_pt + np.array([0.0, 110.0], dtype=np.float32), root_pt + np.array([0.0, 210.0], dtype=np.float32)
        pts = np.column_stack([pts_x, pts_y]).astype(np.float32)
        dists = np.linalg.norm(pts - root_pt[None, :], axis=1)
        max_d = float(np.percentile(dists, 97))
        mid_mask = (dists > max_d * 0.43) & (dists < max_d * 0.55)
        tip_mask = (dists > max_d * 0.84) & (dists < max_d * 0.95)
        mid_pt = pts[mid_mask].mean(axis=0) if np.any(mid_mask) else (root_pt + np.array([0.0, max_d * 0.48]))
        tip_pt = pts[tip_mask].mean(axis=0) if np.any(tip_mask) else (root_pt + np.array([0.0, max_d * 0.90]))
        return mid_pt.astype(np.float32), tip_pt.astype(np.float32)

    el_L, wr_L = _trace_limb_joints(armL_rgba[..., 3], sh_L)
    el_R, wr_R = _trace_limb_joints(armR_rgba[..., 3], sh_R)

    # Hip pivots
    l_xs = np.where(legL_rgba[min(hc - 1, crotch_y + 20), :, 3] > 64)[0]
    r_xs = np.where(legR_rgba[min(hc - 1, crotch_y + 20), :, 3] > 64)[0]
    hip_L = np.array([float(np.mean(l_xs)) if len(l_xs) else neck_x - 36.0, float(crotch_y - 6)], dtype=np.float32)
    hip_R = np.array([float(np.mean(r_xs)) if len(r_xs) else neck_x + 36.0, float(crotch_y - 6)], dtype=np.float32)
    kn_L, an_L = _trace_limb_joints(legL_rgba[..., 3], hip_L)
    kn_R, an_R = _trace_limb_joints(legR_rgba[..., 3], hip_R)

    # Head landmarks for realistic jaw lip-sync & eyelid blink warp!
    hy, hx = np.where(head_rgba[..., 3] > 80)
    hy0, hy1 = (int(hy.min()), int(hy.max())) if len(hy) else (0, neck_y)
    hx0, hx1 = (int(hx.min()), int(hx.max())) if len(hx) else (neck_x - 70, neck_x + 70)
    head_crop = head_rgba[max(0, hy0 - 12) : min(hc, hy1 + 14), max(0, hx0 - 16) : min(wc, hx1 + 16)].copy()

    def _rest_deg(p_a: np.ndarray, p_b: np.ndarray) -> float:
        return math.degrees(math.atan2(float(p_b[1] - p_a[1]), float(p_b[0] - p_a[0])))

    return {
        "w": wc,
        "h": hc,
        "neck": np.array([float(neck_x), float(neck_y + 6)], dtype=np.float32),
        "torso": torso_rgba,
        "head_crop": head_crop,
        "head_origin": (max(0, hx0 - 16), max(0, hy0 - 12)),
        "armL": {"rgba": armL_rgba, "p1": sh_L, "p2": el_L, "p3": wr_L, "rest_deg": _rest_deg(sh_L, wr_L)},
        "armR": {"rgba": armR_rgba, "p1": sh_R, "p2": el_R, "p3": wr_R, "rest_deg": _rest_deg(sh_R, wr_R)},
        "legL": {"rgba": legL_rgba, "p1": hip_L, "p2": kn_L, "p3": an_L, "rest_deg": _rest_deg(hip_L, an_L)},
        "legR": {"rgba": legR_rgba, "p1": hip_R, "p2": kn_R, "p3": an_R, "rest_deg": _rest_deg(hip_R, an_R)},
    }


# ============================================================================
# 2. VOLUME-PRESERVING ORTHOGONAL DUAL-BONE SKINNING & FACIAL BLINK/LIP-SYNC
# ============================================================================
def _rot2d(deg: float) -> np.ndarray:
    rad = math.radians(deg)
    c, s = math.cos(rad), math.sin(rad)
    return np.array([[c, -s], [s, c]], dtype=np.float32)


def _seg_dist_grid(px: np.ndarray, py: np.ndarray, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    ab = b - a
    denom = float(ab[0] * ab[0] + ab[1] * ab[1]) + 1e-6
    t = np.clip(((px - a[0]) * ab[0] + (py - a[1]) * ab[1]) / denom, 0.0, 1.0)
    cx = a[0] + t * ab[0]
    cy = a[1] + t * ab[1]
    return np.sqrt((px - cx) ** 2 + (py - cy) ** 2)


def warp_two_bone_limb(
    limb_info: dict,
    d_deg1: float,
    d_deg2: float,
    pad: int = 260,
) -> tuple[np.ndarray, tuple[int, int], np.ndarray]:
    """Smoothly bend a realistic 2-bone limb (`p1 -> p2 -> p3`) via orthogonal rotation-field `cv2.remap`.
    Returns `(warped_roi_rgba, (roi_x0, roi_y0)_in_padded_rig_coords, wrist_pos_in_padded_rig_coords)`.
    """
    src = limb_info["rgba"]
    s0, e0, w0 = limb_info["p1"], limb_info["p2"], limb_info["p3"]
    r1 = _rot2d(d_deg1)
    r12 = _rot2d(d_deg1 + d_deg2)

    pad_vec = np.array([float(pad), float(pad)], dtype=np.float32)
    s_new = s0 + pad_vec
    e_new = s_new + r1 @ (e0 - s0)
    w_new = e_new + r12 @ (w0 - e0)

    # Tight ROI around deformed limb segments (+115px margin for sleeve/pad thickness & hand)
    pts_x = [s_new[0], e_new[0], w_new[0]]
    pts_y = [s_new[1], e_new[1], w_new[1]]
    margin = 125
    rx0 = max(0, int(math.floor(min(pts_x))) - margin)
    ry0 = max(0, int(math.floor(min(pts_y))) - margin)
    rx1 = int(math.ceil(max(pts_x))) + margin
    ry1 = int(math.ceil(max(pts_y))) + margin

    yy, xx = np.mgrid[ry0:ry1, rx0:rx1].astype(np.float32)
    if abs(d_deg2) < 0.35:
        # Pure single-bone rotation fast path
        w2 = np.zeros_like(xx)
    else:
        d1 = _seg_dist_grid(xx, yy, s_new, e_new)
        d2 = _seg_dist_grid(xx, yy, e_new, w_new)
        w2 = 1.0 / (1.0 + np.exp(np.clip((d2 - d1) / 14.0, -18.0, 18.0)))

    ang_rad = np.radians(d_deg1 + w2 * d_deg2)
    ca, sa = np.cos(ang_rad), np.sin(ang_rad)
    dx = xx - e_new[0]
    dy = yy - e_new[1]
    # Inverse orthogonal rotation around shared elbow/knee pivot E' -> E0!
    src_x = e0[0] + (ca * dx + sa * dy)
    src_y = e0[1] + (-sa * dx + ca * dy)

    warped = _bilinear_remap_rgba(src, src_x, src_y)
    return warped, (rx0, ry0), w_new


def animate_realistic_head(
    head_crop: np.ndarray,
    t: float,
    voice_amp: float,
    tilt_deg: float = 0.0,
    yaw_deg: float = 0.0,
    tears: float = 0.0,
    roar_boost: float = 0.0,
    eyes_closed: bool = False,
) -> np.ndarray:
    """Apply live 30fps jaw lip-sync warp, smooth periodic eyelid blink warp, tear streaks & 2.5D head tilt!"""
    hh, hw = head_crop.shape[:2]
    yy, xx = np.mgrid[0:hh, 0:hw].astype(np.float32)

    cx = hw * 0.50
    eye_y = hh * 0.48
    mouth_y = hh * 0.72

    # 1. Periodic smooth eyelid blink (every 2.85s)
    blink_phase = (t + 0.35) % 2.85
    blink = 1.0 if eyes_closed else (math.sin(((blink_phase - 2.66) / 0.19) * math.pi) if blink_phase > 2.66 else 0.0)

    src_x = xx.copy()
    src_y = yy.copy()

    if blink > 0.02:
        for side in (-1.0, 1.0):
            ex = cx + side * (hw * 0.155)
            ew = np.exp(-(((xx - ex) / (hw * 0.095)) ** 2 + ((yy - eye_y) / (hh * 0.052)) ** 2))
            # Pull upper eyelid skin smoothly downward across eye center
            above = np.clip((eye_y + hh * 0.025 - yy) / (hh * 0.055), -0.3, 1.0)
            src_y -= ew * above * (hh * 0.046) * blink

    # 2. Voice-reactive lower jaw drop & natural speaking mouth aperture
    mouth_open = min(1.0, max(voice_amp * 0.85, roar_boost))
    if mouth_open > 0.05:
        jaw_mask = np.exp(-(((xx - cx) / (hw * 0.22)) ** 2 + ((yy - (hh * 0.80)) / (hh * 0.14)) ** 2))
        below_lip = 1.0 / (1.0 + np.exp(-(yy - mouth_y) / 4.5))
        drop_px = mouth_open * (hh * 0.045)
        src_y -= jaw_mask * below_lip * drop_px

    warped = _bilinear_remap_rgba(head_crop, src_x, src_y)

    # Subtle shaded oral aperture right between the parted lips when speaking/roaring
    if mouth_open > 0.14:
        lip_rx = hw * (0.072 + 0.025 * mouth_open)
        lip_ry = hh * (0.008 + 0.022 * mouth_open)
        lip_cy = mouth_y + mouth_open * (hh * 0.015)
        dist_lip = ((xx - cx) / max(1.0, lip_rx)) ** 2 + ((yy - lip_cy) / max(1.0, lip_ry)) ** 2
        inside = np.clip(1.0 - dist_lip, 0.0, 1.0) * (warped[..., 3] / 255.0)
        if np.any(inside > 0.02):
            w_in = (inside * min(0.88, mouth_open * 1.1))[..., None]
            # Upper edge subtle tooth hint, deeper dark warm interior below
            is_teeth = (yy < lip_cy - lip_ry * 0.22)[..., None].astype(np.float32)
            mouth_col = is_teeth * np.array([232, 226, 218], dtype=np.float32) + (1.0 - is_teeth) * np.array([42, 16, 16], dtype=np.float32)
            warped[..., :3] = np.clip(warped[..., :3].astype(np.float32) * (1.0 - w_in) + mouth_col * w_in, 0, 255).astype(np.uint8)

    # 3. Glistening translucent tears in emotional scenes
    if tears > 0.05:
        pil_h = Image.fromarray(warped, "RGBA")
        d = ImageDraw.Draw(pil_h, "RGBA")
        for side in (-1, 1):
            tx = int(cx + side * hw * 0.145)
            ty0 = int(eye_y + hh * 0.03)
            t_len = int(hh * (0.07 + 0.11 * tears) + math.sin(t * 4.5 + side) * 3)
            alpha_t = int(165 * min(1.0, tears))
            d.line([(tx, ty0), (tx + side * 2, ty0 + t_len)], fill=(235, 248, 255, alpha_t), width=3)
            d.ellipse([tx - 3, ty0 + t_len - 2, tx + 4, ty0 + t_len + 5], fill=(240, 250, 255, alpha_t))
        warped = np.asarray(pil_h)

    # 4. Subtle 2.5D head tilt & yaw around neck base
    if abs(tilt_deg) > 0.1 or abs(yaw_deg) > 0.1:
        pil_rot = Image.fromarray(warped, "RGBA").rotate(tilt_deg, resample=Image.BICUBIC, center=(cx, hh - 14.0))
        if abs(yaw_deg) > 0.1:
            dx_y = int(round(yaw_deg * 0.8))
            canv_h = Image.new("RGBA", (hw, hh), (0, 0, 0, 0))
            canv_h.paste(pil_rot, (dx_y, 0))
            pil_rot = canv_h
        warped = np.asarray(pil_rot)
    return warped


def _alpha_paste_np(dst_rgb: np.ndarray, src_rgba: np.ndarray, x0: int, y0: int) -> None:
    sh, sw = src_rgba.shape[:2]
    dh, dw = dst_rgb.shape[:2]
    sx0 = max(0, -x0)
    sy0 = max(0, -y0)
    dx0 = max(0, x0)
    dy0 = max(0, y0)
    cw = min(sw - sx0, dw - dx0)
    ch = min(sh - sy0, dh - dy0)
    if cw <= 0 or ch <= 0:
        return
    sub_s = src_rgba[sy0 : sy0 + ch, sx0 : sx0 + cw]
    a = (sub_s[..., 3:4].astype(np.float32)) / 255.0
    sub_d = dst_rgb[dy0 : dy0 + ch, dx0 : dx0 + cw].astype(np.float32)
    dst_rgb[dy0 : dy0 + ch, dx0 : dx0 + cw] = np.clip(sub_d * (1.0 - a) + sub_s[..., :3].astype(np.float32) * a, 0, 255).astype(np.uint8)


def _rgba_paste_np(dst_rgba: np.ndarray, src_rgba: np.ndarray, x0: int, y0: int) -> None:
    sh, sw = src_rgba.shape[:2]
    dh, dw = dst_rgba.shape[:2]
    sx0, sy0 = max(0, -x0), max(0, -y0)
    dx0, dy0 = max(0, x0), max(0, y0)
    cw, ch = min(sw - sx0, dw - dx0), min(sh - sy0, dh - dy0)
    if cw <= 0 or ch <= 0:
        return
    s = src_rgba[sy0 : sy0 + ch, sx0 : sx0 + cw].astype(np.float32)
    d = dst_rgba[dy0 : dy0 + ch, dx0 : dx0 + cw].astype(np.float32)
    sa = s[..., 3:4] / 255.0
    da = d[..., 3:4] / 255.0
    out_a = sa + da * (1.0 - sa)
    safe_a = np.maximum(out_a, 1e-5)
    out_rgb = (s[..., :3] * sa + d[..., :3] * da * (1.0 - sa)) / safe_a
    dst_rgba[dy0 : dy0 + ch, dx0 : dx0 + cw, :3] = np.clip(out_rgb, 0, 255).astype(np.uint8)
    dst_rgba[dy0 : dy0 + ch, dx0 : dx0 + cw, 3:4] = np.clip(out_a * 255.0, 0, 255).astype(np.uint8)


# ============================================================================
# 3. HIGH-CRAFT SHADED PROPS (KASHMIR-WILLOW BAT & GOLDEN WORLD CUP TROPHY)
# ============================================================================
def _build_realistic_bat_rgba() -> Image.Image:
    # 4x supersampled wood-grained Kashmir-willow cricket bat (pivot at handle grip (70, 50))
    im = Image.new("RGBA", (140, 520), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    # Rubber grip with realistic chevron shading
    for y in range(20, 165):
        shade = int(225 - 40 * abs((y - 20) % 14 - 7) / 7.0)
        d.line([(58, y), (82, y)], fill=(shade, shade, min(255, shade + 10), 255), width=1)
    d.rounded_rectangle([57, 18, 83, 166], radius=9, outline=(32, 28, 26, 255), width=3)
    # Blue rubber grip band
    d.rectangle([57, 140, 83, 162], fill=(32, 92, 205, 255))

    # Willow blade with 3D central ridge bevel & wood grain streaks
    rng = np.random.default_rng(18)
    for y in range(166, 495):
        t_sh = min(1.0, (y - 166) / 26.0)
        hw = int(13 + 33 * t_sh)
        if y > 476:
            hw = int(hw * math.sqrt(max(0.05, 1.0 - ((y - 476) / 20.0) ** 2)))
        for x in range(70 - hw, 70 + hw + 1):
            nx = (x - 70) / max(1.0, float(hw))
            # 3D bevel highlight on left-center ridge, warm shadow on right bevel
            bevel = 1.06 - 0.18 * abs(nx + 0.15) - (0.10 if nx > 0.2 else 0.0)
            grain = math.sin(x * 0.65 + rng.normal(0, 0.08)) * 6.0
            r = int(np.clip(226 * bevel + grain, 120, 248))
            g = int(np.clip(186 * bevel + grain * 0.8, 95, 215))
            b = int(np.clip(128 * bevel + grain * 0.5, 60, 160))
            im.putpixel((x, y), (r, g, b, 255))
    return im.filter(ImageFilter.SMOOTH_MORE)


def _build_realistic_trophy_rgba() -> Image.Image:
    # Gleaming ICC-style Metallic Gold World Cup Trophy (globe + 3 sweeping metallic columns)
    im = Image.new("RGBA", (280, 360), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    cx = 140
    # Dark mahogany & gold pedestal base
    d.rounded_rectangle([cx - 72, 295, cx + 72, 338], radius=10, fill=(58, 32, 18, 255), outline=(215, 168, 52, 255), width=4)
    d.rounded_rectangle([cx - 56, 276, cx + 56, 298], radius=6, fill=(212, 162, 42, 255))
    # 3 sweeping gold/silver columns cradling the golden cricket globe!
    for offset, col in [(-38, (238, 195, 72, 255)), (38, (205, 155, 38, 255)), (0, (255, 226, 118, 255))]:
        pts = []
        for k in range(32):
            u = k / 31.0
            y = int(278 - u * 185)
            curve = math.sin(u * math.pi) * (-18 if offset == 0 else (18 if offset > 0 else -18))
            x = int(cx + offset * (0.45 + 0.75 * u) + curve)
            pts.append((x, y))
        d.line(pts, fill=col, width=16)
    # Golden World Globe at top with specular sheen
    for r_i in range(62, 0, -1):
        u = 1.0 - r_i / 62.0
        r = int(218 + 37 * u)
        g = int(162 + 78 * u)
        b = int(32 + 95 * (u ** 2))
        d.ellipse([cx - r_i - int(u * 10), 92 - r_i - int(u * 10), cx + r_i - int(u * 10), 92 + r_i - int(u * 10)], fill=(r, g, b, 255))
    # Seam ring around globe
    d.arc([cx - 60, 58, cx + 60, 126], start=10, end=170, fill=(255, 248, 200, 220), width=4)
    return im


_BAT_IM = _build_realistic_bat_rgba()
_TROPHY_IM = _build_realistic_trophy_rgba()


def assemble_character_pose(rig: dict, pose: dict, t: float, voice_amp: float) -> np.ndarray:
    """Assemble and skin all 6 realistic character layers + props onto a padded RGBA canvas."""
    pad = 280
    cw, ch = rig["w"] + pad * 2, rig["h"] + pad * 2
    canv = np.zeros((ch, cw, 4), dtype=np.uint8)

    # Smooth walking leg motion if walk_speed > 0
    walk_ph = pose.get("walk_phase")
    hipL_d = float(pose.get("hipL", 0.0))
    knL_d = float(pose.get("kneeL", 0.0))
    hipR_d = float(pose.get("hipR", 0.0))
    knR_d = float(pose.get("kneeR", 0.0))
    bob_y = int(round(math.sin(t * 2.7) * 3.0))
    if walk_ph is not None:
        s = math.sin(walk_ph)
        hipL_d += s * 13.0
        knL_d += max(0.0, -s) * 18.0
        hipR_d -= s * 13.0
        knR_d += max(0.0, s) * 18.0
        bob_y -= int(abs(math.cos(walk_ph)) * 9.0)

    # 1. Skinned Left & Right Legs
    legL_w, (lx0, ly0), _ = warp_two_bone_limb(rig["legL"], hipL_d, knL_d, pad=pad)
    legR_w, (rx0, ry0), _ = warp_two_bone_limb(rig["legR"], hipR_d, knR_d, pad=pad)
    _rgba_paste_np(canv, legL_w, lx0, ly0 + bob_y)
    _rgba_paste_np(canv, legR_w, rx0, ry0 + bob_y)

    # 2. Torso
    _rgba_paste_np(canv, rig["torso"], pad, pad + bob_y)

    # 3. Skinned Arms — supports pose-invariant `abs_shL` / `abs_shR` screen angles (+90=down, -90=up, 0=right, 180=left)!
    def _short_ang_diff(target_deg: float, rest_deg: float) -> float:
        d = (target_deg - rest_deg + 180.0) % 360.0 - 180.0
        return d

    if "abs_shL" in pose:
        shL_d = _short_ang_diff(float(pose["abs_shL"]), rig["armL"]["rest_deg"])
    else:
        shL_d = float(pose.get("shL", 0.0))
    if "abs_shR" in pose:
        shR_d = _short_ang_diff(float(pose["abs_shR"]), rig["armR"]["rest_deg"])
    else:
        shR_d = float(pose.get("shR", 0.0))

    elL_d = float(pose.get("elL", 0.0))
    elR_d = float(pose.get("elR", 0.0))
    armL_w, (alx, aly), wrL_pos = warp_two_bone_limb(rig["armL"], shL_d, elL_d, pad=pad)
    armR_w, (arx, ary), wrR_pos = warp_two_bone_limb(rig["armR"], shR_d, elR_d, pad=pad)

    armL_front = bool(pose.get("armL_front", float(pose.get("abs_shL", 90.0)) < 20.0 or abs(elL_d) > 45))
    armR_front = bool(pose.get("armR_front", float(pose.get("abs_shR", 90.0)) < 20.0 or abs(elR_d) > 45))

    if not armL_front:
        _rgba_paste_np(canv, armL_w, alx, aly + bob_y)
    if not armR_front:
        _rgba_paste_np(canv, armR_w, arx, ary + bob_y)

    # 4. Realistic Animated Head (Eye Blinks + Voice Lip-Sync + Perspective Head Tilt + Tears!)
    head_anim = animate_realistic_head(
        rig["head_crop"],
        t=t,
        voice_amp=voice_amp if pose.get("talking", True) else 0.0,
        tilt_deg=float(pose.get("head_tilt", 0.0)) + math.sin(t * 2.3) * 1.4,
        yaw_deg=float(pose.get("head_yaw", 0.0)),
        tears=float(pose.get("tears", 0.0)),
        roar_boost=float(pose.get("roar", 0.0)),
        eyes_closed=bool(pose.get("eyes_closed", False)),
    )
    hx0, hy0 = rig["head_origin"]
    _rgba_paste_np(canv, head_anim, pad + hx0, pad + hy0 + bob_y)

    # 5. Raised / Active Front Arms & Realistic Props!
    if armL_front:
        _rgba_paste_np(canv, armL_w, alx, aly + bob_y)
    if armR_front:
        _rgba_paste_np(canv, armR_w, arx, ary + bob_y)

    prop = pose.get("prop")
    if prop == "bat_L" or prop == "bat_R":
        wr = wrL_pos if prop == "bat_L" else wrR_pos
        bat_ang = float(pose.get("bat_angle", -15.0))
        bat_rot = _BAT_IM.rotate(-bat_ang, resample=Image.BICUBIC, expand=True)
        # Align rotated handle grip center onto wrist
        rad = math.radians(bat_ang)
        # Vector from image center (70, 260) to grip (70, 55) is (0, -205)
        gx = bat_rot.width / 2.0 - (-205.0) * math.sin(rad)
        gy = bat_rot.height / 2.0 + (-205.0) * math.cos(rad)
        _rgba_paste_np(canv, np.asarray(bat_rot), int(wr[0] - gx), int(wr[1] + bob_y - gy))
    elif prop == "trophy":
        mid_wr = 0.5 * (wrL_pos + wrR_pos)
        tr_arr = np.asarray(_TROPHY_IM)
        _rgba_paste_np(canv, tr_arr, int(mid_wr[0] - tr_arr.shape[1] / 2), int(mid_wr[1] + bob_y - tr_arr.shape[0] * 0.84))

    return canv


# ============================================================================
# 4. BROADCAST UI OVERLAYS: SCOREBOARDS, GOLDEN PLAQUE, TORN CAPTIONS & WIPES
# ============================================================================
def _load_font(size: int) -> ImageFont.FreeTypeFont:
    for fp in [
        r"C:\Windows\Fonts\impact.ttf",
        r"C:\Windows\Fonts\ariblk.ttf",
        r"C:\Windows\Fonts\arialbd.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ]:
        if os.path.exists(fp):
            return ImageFont.truetype(fp, size)
    return ImageFont.load_default()


def draw_broadcast_scoreboard(im: Image.Image, big_txt: str, sub_txt: str, badge_txt: str = "", accent=(255, 214, 58)) -> None:
    overlay = Image.new("RGBA", im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    bw, bh = 540, 235
    bx, by = (W - bw) // 2, 165
    # Glassmorphic dark broadcast card with golden rim
    d.rounded_rectangle([bx, by + 8, bx + bw, by + bh + 8], radius=24, fill=(0, 0, 0, 110))
    d.rounded_rectangle([bx, by, bx + bw, by + bh], radius=24, fill=(14, 19, 32, 224), outline=(*accent, 235), width=4)
    f_big = _load_font(96)
    f_sub = _load_font(34)
    f_bdg = _load_font(25)
    d.text((W // 2, by + 76), big_txt, font=f_big, fill=(*accent, 255), anchor="mm")
    d.text((W // 2, by + 158), sub_txt, font=f_sub, fill=(246, 244, 238, 255), anchor="mm")
    if badge_txt:
        d.text((W // 2, by + 200), badge_txt, font=f_bdg, fill=(92, 242, 132, 255), anchor="mm")
    im.paste(Image.alpha_composite(im.convert("RGBA"), overlay).convert("RGB"))


def draw_yellow_milestone_tag(im: Image.Image, text: str, t: float) -> None:
    if not text:
        return
    u = min(1.0, t / 0.25)
    sc = 0.7 + 0.3 * (1.0 - (1.0 - u) ** 3)
    f = _load_font(max(18, int(42 * sc)))
    tag = Image.new("RGBA", (660, 110), (0, 0, 0, 0))
    d = ImageDraw.Draw(tag)
    bbox = d.textbbox((0, 0), text, font=f)
    tw = bbox[2] - bbox[0]
    bw, bh = tw + 56, 74
    x0, y0 = (660 - bw) // 2, (110 - bh) // 2
    d.rounded_rectangle([x0 + 4, y0 + 6, x0 + bw + 4, y0 + bh + 6], radius=8, fill=(0, 0, 0, 95))
    d.rounded_rectangle([x0, y0, x0 + bw, y0 + bh], radius=8, fill=(247, 214, 48, 248), outline=(28, 24, 20, 255), width=3)
    d.text((330, 55), text, font=f, fill=(20, 18, 16, 255), anchor="mm")
    rot = tag.rotate(2.2, resample=Image.BICUBIC, expand=True)
    im.paste(rot.convert("RGB"), (W // 2 - rot.width // 2, int(H * 0.088) - rot.height // 2), rot.getchannel("A"))


def draw_torn_white_caption(im: Image.Image, words: list[str], active_idx: int) -> None:
    clean = [w.strip("!?.,:;…").upper() for w in words if w.strip("!?.,:;…")]
    if not clean:
        return
    f = _load_font(54)
    dummy = ImageDraw.Draw(im)
    widths = [dummy.textbbox((0, 0), w, font=f)[2] for w in clean]
    gap = 18
    tot_w = sum(widths) + gap * (len(clean) - 1)
    bw, bh = tot_w + 76, 94
    strip = Image.new("RGBA", (bw + 28, bh + 28), (0, 0, 0, 0))
    d = ImageDraw.Draw(strip)

    rng = np.random.default_rng(sum( ord(c) for c in "".join(clean) ) + 7)
    pts = []
    for x in range(12, 12 + bw + 1, 18):
        pts.append((x, 10 + int(rng.integers(-3, 4))))
    for y in range(10, 10 + bh + 1, 14):
        pts.append((12 + bw + int(rng.integers(-6, 7)), y))
    for x in range(12 + bw, 11, -18):
        pts.append((x, 10 + bh + int(rng.integers(-3, 4))))
    for y in range(10 + bh, 9, -14):
        pts.append((12 + int(rng.integers(-6, 7)), y))

    sh_pts = [(px + 4, py + 7) for px, py in pts]
    d.polygon(sh_pts, fill=(0, 0, 0, 110))
    d.polygon(pts, fill=(250, 248, 243, 252))

    cx = 12 + 38
    cy = 10 + bh // 2
    for idx, (w_txt, ww) in enumerate(zip(clean, widths)):
        col = (218, 44, 34, 255) if idx == active_idx else (22, 22, 24, 255)
        d.text((cx, cy), w_txt, font=f, fill=col, anchor="lm")
        cx += ww + gap

    im.paste(strip.convert("RGB"), (W // 2 - strip.width // 2, int(H * 0.775) - strip.height // 2), strip.getchannel("A"))


def draw_golden_hero_plaque(im: Image.Image, hero_name: str, t: float) -> None:
    u = min(1.0, t / 0.30)
    sc = 0.75 + 0.25 * (1.0 - (1.0 - u) ** 3)
    pw, ph = int(820 * sc), int(132 * sc)
    pl = Image.new("RGBA", (pw + 24, ph + 24), (0, 0, 0, 0))
    d = ImageDraw.Draw(pl)
    d.rounded_rectangle([12, 18, 12 + pw, 18 + ph], radius=20, fill=(0, 0, 0, 130))
    d.rounded_rectangle([12, 10, 12 + pw, 10 + ph], radius=20, fill=(244, 196, 48, 252), outline=(88, 54, 12, 255), width=6)
    d.rounded_rectangle([24, 22, pw, ph - 2], radius=14, outline=(255, 236, 145, 220), width=3)
    f = _load_font(max(24, int(82 * sc)))
    d.text((12 + pw // 2, 10 + ph // 2), hero_name.upper(), font=f, fill=(28, 18, 8, 255), anchor="mm")
    im.paste(pl.convert("RGB"), (W // 2 - pl.width // 2, int(H * 0.655) - pl.height // 2), pl.getchannel("A"))


def torn_paper_wipe(prev_im: Image.Image, curr_im: Image.Image, prog: float, mode_idx: int) -> Image.Image:
    p = prog * prog * (3.0 - 2.0 * prog)
    out = prev_im.copy()
    mask = Image.new("L", (W, H), 0)
    md = ImageDraw.Draw(mask)
    ed = ImageDraw.Draw(out, "RGBA")
    rng = np.random.default_rng(700 + mode_idx * 53)

    if mode_idx % 2 == 0:
        ex = int(W * (1.0 - p))
        pts = [(ex + int(rng.integers(-10, 11)), y) for y in range(0, H + 24, 24)]
        poly = pts + [(W + 20, H + 20), (W + 20, -20)]
        md.polygon(poly, fill=255)
        out.paste(curr_im, (0, 0), mask)
        tear_band = [(px - 16, py) for px, py in pts] + [(px + 4, py) for px, py in reversed(pts)]
        ed.polygon([(px - 7, py) for px, py in tear_band], fill=(0, 0, 0, 75))
        ed.polygon(tear_band, fill=(250, 247, 240, 255))
    else:
        ey = int(H * (1.0 - p))
        pts = [(x, ey + int(rng.integers(-10, 11))) for x in range(0, W + 24, 24)]
        poly = pts + [(W + 20, H + 20), (-20, H + 20)]
        md.polygon(poly, fill=255)
        out.paste(curr_im, (0, 0), mask)
        tear_band = [(px, py - 16) for px, py in pts] + [(px, py + 4) for px, py in reversed(pts)]
        ed.polygon([(px, py - 7) for px, py in tear_band], fill=(0, 0, 0, 75))
        ed.polygon(tear_band, fill=(250, 247, 240, 255))
    return out


# ============================================================================
# 5. 14 CINEMATIC REALISTIC ANIMATED STORY SCENES FOR VIRAT KOHLI
# ============================================================================
def _pose_for_scene(scene_idx: int, t: float, dur: float) -> tuple[str, str, dict, str, dict]:
    """Return `(bg_key, char_key, pose_dict, yellow_tag, extra_fx)` using pose-invariant `abs_shL`/`abs_shR`!
    Angle key: +90 = straight DOWN, -90 = straight UP to sky, 180/-180 = LEFT, 0 = RIGHT.
    """
    p = min(1.0, max(0.0, t / max(dur, 0.1)))
    ease = p * p * (3.0 - 2.0 * p)

    if scene_idx == 0:
        if p < 0.48:
            return (
                "delhi_3am", "young",
                {
                    "x": W * 0.50, "y": H * 0.86, "scale": 1.04,
                    "tears": 0.95, "head_tilt": 6.0,
                    "abs_shL": -140.0, "elL": 108.0 + 9.0 * math.sin(t * 5.0), "armL_front": True,
                    "abs_shR": 78.0, "elR": 8.0,
                },
                "RAAT 3:00 AM", {},
            )
        else:
            u = (p - 0.48) / 0.52
            return (
                "kotla_day", "young",
                {
                    "x": W * (0.44 + 0.06 * u), "y": H * (0.83 + 0.04 * u), "scale": 0.96 + 0.10 * u,
                    "walk_phase": t * 9.0 if u < 0.8 else None,
                    "abs_shL": 98.0, "elL": -14.0, "prop": "bat_L", "bat_angle": 16.0,
                    "abs_shR": 76.0 + 10.0 * math.sin(t * 9.0), "elR": 12.0,
                },
                "SUBAH 9 BAJE • MAIDAAN PAR", {},
            )

    if scene_idx == 1:
        return (
            "kotla_day", "young",
            {
                "x": W * (0.40 + 0.08 * ease), "y": H * 0.86, "scale": 1.03,
                "walk_phase": t * 8.0 if p < 0.75 else None,
                "head_yaw": 4.0,
                "abs_shL": 100.0, "elL": -12.0, "prop": "bat_L", "bat_angle": 16.0,
                "abs_shR": 76.0, "elR": 10.0,
            },
            "DEC 2006 • FEROZ SHAH KOTLA",
            {"scoreboard": ("64 / 5", "DELHI • RANJI TROPHY", "FOLLOW-ON DANGER", (255, 102, 88))},
        )

    if scene_idx == 2:
        lift = min(1.0, p * 1.4)
        return (
            "kotla_day", "young",
            {
                "x": W * 0.50, "y": H * 0.86, "scale": 1.05,
                "abs_shL": 100.0 - 210.0 * lift, "elL": 10.0, "prop": "bat_L", "bat_angle": 16.0 - 155.0 * lift,
                "abs_shR": 76.0, "elR": 10.0,
            },
            "",
            {"scoreboard": ("40*", "18 YR OLD • NOT OUT", "STUMPS DAY 2", (102, 245, 140))},
        )

    if scene_idx == 3:
        wipe = math.sin(t * 4.5) * 9.0
        return (
            "delhi_3am", "young",
            {
                "x": W * 0.50, "y": H * 0.86, "scale": 1.07,
                "tears": 1.0, "head_tilt": 8.0,
                "abs_shL": -142.0, "elL": 110.0 + wipe, "armL_front": True,
                "abs_shR": 80.0, "elR": 14.0,
            },
            "RAAT 3:00 AM • DELHI", {},
        )

    if scene_idx == 4:
        return (
            "dressing", "young",
            {
                "x": W * 0.50, "y": H * 0.86, "scale": 0.98, "alpha": 0.28,
                "head_tilt": 7.0, "eyes_closed": True,
                "abs_shL": 102.0, "elL": 0.0, "abs_shR": 78.0, "elR": 0.0,
            },
            "DRESSING ROOM • SANNATA", {},
        )

    if scene_idx == 5:
        return (
            "dressing", "young",
            {
                "x": W * (0.62 - 0.12 * ease), "y": H * (0.81 + 0.05 * ease), "scale": 0.90 + 0.16 * ease,
                "walk_phase": t * 8.5 if p < 0.85 else None,
                "tears": 0.8,
                "abs_shL": 98.0, "elL": -12.0, "prop": "bat_L", "bat_angle": 16.0,
                "abs_shR": 76.0, "elR": 12.0,
            },
            "SUBAH 8 BAJE", {},
        )

    if scene_idx == 6:
        sw = min(1.0, p * 1.5)
        return (
            "dressing", "young",
            {
                "x": W * 0.50, "y": H * 0.86, "scale": 1.08,
                "tears": 0.45, "roar": 0.25,
                "abs_shL": 100.0 - 205.0 * sw, "elL": 12.0, "prop": "bat_L", "bat_angle": 15.0 - 150.0 * sw,
                "abs_shR": 76.0 - 92.0 * sw, "elR": -18.0 * sw,
            },
            "PAPA KA SAPNA", {},
        )

    if scene_idx == 7:
        swing = min(1.0, max(0.0, (p - 0.22) / 0.32))
        sw_e = swing * swing * (3.0 - 2.0 * swing)
        return (
            "kotla_day", "young",
            {
                "x": W * (0.46 + 0.05 * sw_e), "y": H * 0.86, "scale": 1.06,
                "hipL": -12.0 * sw_e, "kneeL": 16.0 * sw_e,
                "hipR": 9.0 * sw_e, "kneeR": 8.0 * sw_e,
                "head_yaw": 5.0 * sw_e, "roar": 0.65 if 0.35 < p < 0.8 else 0.0,
                "abs_shL": 98.0 - 38.0 * sw_e, "elL": -18.0 - 35.0 * sw_e,
                "abs_shR": 76.0 - 126.0 * sw_e, "elR": 12.0 - 24.0 * sw_e,
                "prop": "bat_R",
                "bat_angle": 24.0 - 92.0 * sw_e,
            },
            "",
            {"ball_hit_p": p},
        )

    if scene_idx == 8:
        runs = int(round(40 + 50 * min(1.0, ease * 1.3)))
        lift = min(1.0, ease * 1.4)
        return (
            "kotla_day", "young",
            {
                "x": W * 0.50, "y": H * 0.86, "scale": 1.07,
                "tears": 0.4, "roar": 0.4,
                "abs_shL": 100.0 - 210.0 * lift, "elL": 10.0, "prop": "bat_L", "bat_angle": 16.0 - 162.0 * lift,
                "abs_shR": 76.0 - 146.0 * lift, "elR": -10.0,
            },
            "",
            {"scoreboard": (f"{runs}", "RUNS • SAVED DELHI", "HEROIC INNINGS" if runs >= 90 else "", (102, 245, 140))},
        )

    if scene_idx == 9:
        fold = ease
        return (
            "delhi_3am", "young",
            {
                "x": W * 0.50, "y": H * 0.86, "scale": 1.07,
                "tears": 1.0, "eyes_closed": fold > 0.45, "head_tilt": 8.0 * fold,
                "abs_shL": 102.0 - 26.0 * fold, "elL": -112.0 * fold, "armL_front": True,
                "abs_shR": 78.0 + 26.0 * fold, "elR": 112.0 * fold, "armR_front": True,
            },
            "",
            {"embers": True},
        )

    if scene_idx == 10:
        return (
            "stadium_night", "king",
            {
                "x": W * 0.50, "y": H * (0.81 + 0.06 * ease), "scale": 0.90 + 0.18 * ease,
                "walk_phase": t * 9.5 if p < 0.82 else None,
                "roar": 0.35,
                "abs_shL": 100.0, "elL": -12.0, "prop": "bat_L", "bat_angle": 16.0,
                "abs_shR": 74.0 + 18.0 * math.sin(t * 8.0), "elR": -32.0,
            },
            "CHASE MASTER • #18", {},
        )

    if scene_idx == 11:
        cents = int(round(1 + 49 * min(1.0, ease * 1.3)))
        sky = min(1.0, ease * 1.35)
        return (
            "stadium_night", "king",
            {
                "x": W * 0.50, "y": H * 0.87, "scale": 1.07,
                "head_tilt": -5.0 * sky,
                "abs_shL": 102.0 - 226.0 * sky, "elL": 6.0 * sky,
                "abs_shR": 78.0 - 134.0 * sky, "elR": -6.0 * sky,
            },
            "",
            {"scoreboard": (f"{cents}", "ODI CENTURIES", "WORLD RECORD!" if cents >= 50 else "", (255, 218, 68)), "confetti": True},
        )

    if scene_idx == 12:
        return (
            "stadium_night", "king",
            {
                "x": W * 0.50, "y": H * 0.88, "scale": 1.12,
                "roar": 0.80,
                "abs_shL": -125.0 + 5.0 * math.sin(t * 14.0), "elL": 10.0, "prop": "bat_L", "bat_angle": -152.0,
                "abs_shR": -55.0, "elR": -10.0,
            },
            "",
            {"plaque": "VIRAT KOHLI", "confetti": True},
        )

    lift = min(1.0, max(0.0, (p - 0.08) / 0.55))
    lift_e = lift * lift * (3.0 - 2.0 * lift)
    return (
        "stadium_night", "king",
        {
            "x": W * 0.44, "y": H * 0.88, "scale": 1.05,
            "roar": 0.35,
            "abs_shL": 98.0 - 216.0 * lift_e, "elL": -18.0 + 26.0 * lift_e,
            "abs_shR": 82.0 - 144.0 * lift_e, "elR": 18.0 - 26.0 * lift_e,
            "prop": "trophy",
        },
        "CRICKET DOST KO BHEJO",
        {"confetti": True, "young_callback_alpha": min(1.0, max(0.0, (p - 0.28) / 0.35))},
    )


def render_single_scene_frame(
    bgs: dict[str, Image.Image],
    rigs: dict[str, dict],
    scene_idx: int,
    t: float,
    dur: float,
    voice_amp: float,
    chunk_lbls: list[str],
    active_w_idx: int,
) -> Image.Image:
    p = min(1.0, t / max(dur, 0.1))
    bg_key, char_key, pose, y_tag, fx = _pose_for_scene(scene_idx, t, dur)

    # 1. Cinematic Camera Parallax Push-In on Background
    bg_big = bgs[bg_key]
    pan_dir = 1.0 if scene_idx % 2 == 0 else -1.0
    z = 1.04 + 0.045 * p
    cw, ch = bg_big.width / z, bg_big.height / z
    cx = bg_big.width * 0.5 + pan_dir * (p - 0.5) * 36.0
    cy = bg_big.height * 0.5
    bx0 = max(0.0, min(bg_big.width - cw, cx - cw * 0.5))
    by0 = max(0.0, min(bg_big.height - ch, cy - ch * 0.5))
    frame_im = bg_big.resize((W, H), Image.BICUBIC, box=(bx0, by0, bx0 + cw, by0 + ch))

    if fx.get("embers"):
        # Warm twilight memorial ember glow
        ov = Image.new("RGBA", (W, H), (18, 12, 28, 110))
        d_ov = ImageDraw.Draw(ov)
        d_ov.ellipse([600, 1080, 1060, 1480], fill=(255, 140, 40, 95))
        rng = np.random.default_rng(99)
        for k in range(26):
            ey = int(1360 - ((t * 85 + k * 42) % 620))
            ex = int(820 + math.sin(t * 2.8 + k) * 55 + rng.integers(-40, 41))
            d_ov.ellipse([ex - 4, ey - 4, ex + 4, ey + 4], fill=(255, 210, 110, 210))
        frame_im = Image.alpha_composite(frame_im.convert("RGBA"), ov).convert("RGB")

    frame_np = np.asarray(frame_im).copy()

    # 2. Optional 18-year-old 2006 callback figure standing proudly beside King Kohli on final beat!
    yc_alpha = float(fx.get("young_callback_alpha", 0.0))
    if yc_alpha > 0.02:
        y_canv = assemble_character_pose(
            rigs["young"],
            {"abs_shL": 100.0, "elL": -10.0, "abs_shR": 78.0, "elR": 10.0, "prop": "bat_L", "bat_angle": 16.0, "talking": False},
            t, 0.0,
        )
        ys = 0.78
        y_scaled = _resize_rgba(y_canv, int(y_canv.shape[1] * ys), int(y_canv.shape[0] * ys))
        y_scaled[..., 3] = (y_scaled[..., 3].astype(np.float32) * yc_alpha * 0.94).astype(np.uint8)
        _alpha_paste_np(frame_np, y_scaled, int(W * 0.77 - y_scaled.shape[1] * 0.5), int(H * 0.90 - y_scaled.shape[0] * 0.84))

    # 3. Main Skinned Realistic Virat Kohli Character + Ground Contact Shadow
    char_canv = assemble_character_pose(rigs[char_key], pose, t, voice_amp)
    sc_f = float(pose.get("scale", 1.0))
    if abs(sc_f - 1.0) > 0.01:
        char_canv = _resize_rgba(char_canv, int(char_canv.shape[1] * sc_f), int(char_canv.shape[0] * sc_f))
    if "alpha" in pose:
        char_canv[..., 3] = (char_canv[..., 3].astype(np.float32) * float(pose["alpha"])).astype(np.uint8)

    foot_x = int(pose.get("x", W * 0.5))
    foot_y = int(pose.get("y", H * 0.86))
    # Soft floor shadow under shoes
    sh_pil = Image.fromarray(frame_np)
    d_sh = ImageDraw.Draw(sh_pil, "RGBA")
    d_sh.ellipse([foot_x - 125, foot_y - 26, foot_x + 125, foot_y + 18], fill=(10, 10, 16, 110))
    frame_np = np.asarray(sh_pil).copy()

    # Anchor padded rig feet (`pad + rig_h`) onto `(foot_x, foot_y)`
    pad_scaled = int(280 * sc_f)
    rig_h_scaled = int(rigs[char_key]["h"] * sc_f)
    rig_w_scaled = int(rigs[char_key]["w"] * sc_f)
    px = foot_x - (pad_scaled + rig_w_scaled // 2)
    py = foot_y - (pad_scaled + rig_h_scaled)
    _alpha_paste_np(frame_np, char_canv, px, py)

    out_im = Image.fromarray(frame_np)

    # 4. Dynamic Action FX (Spinning Red Cricket Ball + Golden Impact Sparks, Scoreboards, Confetti, Golden Plaque)
    if "ball_hit_p" in fx:
        bp = float(fx["ball_hit_p"])
        hit_t = 0.40
        d_fx = ImageDraw.Draw(out_im, "RGBA")
        if bp < hit_t:
            u = bp / hit_t
            bx = int(W * 0.05 + (W * 0.44 - W * 0.05) * u)
            by = int(H * 0.62 + (H * 0.72 - H * 0.62) * u + math.sin(u * math.pi) * 35)
        else:
            u = (bp - hit_t) / (1.0 - hit_t)
            bx = int(W * 0.44 - W * 0.52 * u)
            by = int(H * 0.72 - H * 0.36 * u)
            d_fx.line([(int(W * 0.44), int(H * 0.72)), (bx, by)], fill=(255, 214, 64, 195), width=8)
        if abs(bp - hit_t) < 0.08:
            for a_i in range(10):
                ang = a_i * math.pi / 5.0
                d_fx.line(
                    [(int(W * 0.44 + math.cos(ang) * 16), int(H * 0.72 + math.sin(ang) * 16)),
                     (int(W * 0.44 + math.cos(ang) * 74), int(H * 0.72 + math.sin(ang) * 74))],
                    fill=(255, 232, 110, 235), width=5,
                )
        d_fx.ellipse([bx - 18, by - 18, bx + 18, by + 18], fill=(205, 34, 28, 255), outline=(255, 245, 230, 220), width=3)

    if fx.get("confetti"):
        d_cf = ImageDraw.Draw(out_im, "RGBA")
        rng = np.random.default_rng(2026)
        cols = [(255, 212, 58, 230), (54, 134, 255, 225), (250, 248, 242, 225), (242, 108, 48, 225)]
        for k in range(38):
            x0 = int(rng.integers(20, W - 20))
            spd = int(rng.integers(160, 320))
            cy_c = int((rng.integers(0, H) + t * spd) % H)
            cx_c = int(x0 + math.sin(t * 3.0 + k) * 26)
            d_cf.rectangle([cx_c - 8, cy_c - 5, cx_c + 8, cy_c + 5], fill=cols[k % len(cols)])

    if "scoreboard" in fx:
        draw_broadcast_scoreboard(out_im, *fx["scoreboard"])
    if y_tag:
        draw_yellow_milestone_tag(out_im, y_tag, t)
    if "plaque" in fx:
        draw_golden_hero_plaque(out_im, fx["plaque"], t)

    draw_torn_white_caption(out_im, chunk_lbls, active_w_idx)
    return out_im


def _caption_words_at(sc: dict, t: float, dur: float) -> tuple[list[str], int]:
    words = sc.get("words") or []
    if not words:
        return [], 0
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
    return [clean_word(w[2]) for w in ch], active


def _load_bgs_and_rigs(assets_dir: Path) -> tuple[dict[str, Image.Image], dict[str, dict]]:
    bgs = {}
    for key, fn in [
        ("delhi_3am", "bg_delhi_3am.jpg"),
        ("dressing", "bg_dressing_room.jpg"),
        ("kotla_day", "bg_kotla_day.jpg"),
        ("stadium_night", "bg_stadium_night.jpg"),
    ]:
        raw_bg = Image.open(assets_dir / fn).convert("RGB")
        if key == "kotla_day":
            # Crop out foreground boundary roller text artifact cleanly
            raw_bg = raw_bg.crop((0, 0, raw_bg.width, int(raw_bg.height * 0.68)))
        im = cover(raw_bg, W, H)
        bgs[key] = im.resize((int(W * 1.09), int(H * 1.09)), Image.LANCZOS)

    rigs = {
        "young": build_skinned_rig(assets_dir / "char_young_kohli.jpg", target_char_h=1120),
        "king": build_skinned_rig(assets_dir / "char_king_kohli.jpg", target_char_h=1150),
    }
    return bgs, rigs


def _render_segment_worker(task: dict) -> str:
    i, sc, prev_sc = task["i"], task["sc"], task["prev_sc"]
    n, prev_n, g0 = task["n"], task["prev_n"], task["g0"]
    assets_dir = Path(task["assets_dir"])
    clips_dir = Path(task["clips_dir"])
    env = task["env"]

    bgs, rigs = _load_bgs_and_rigs(assets_dir)

    prev_last = None
    if i > 0 and prev_sc is not None:
        pt = max(0.0, (prev_n - 1) / float(FPS))
        pdur = float(prev_sc["dur"])
        pamp = env[min(len(env) - 1, max(0, g0 - 1))]
        plbls, pact = _caption_words_at(prev_sc, pt, pdur)
        prev_last = render_single_scene_frame(bgs, rigs, i - 1, pt, pdur, pamp, plbls, pact)

    out_seg = clips_dir / f"real_seg_{i:02d}.mp4"
    ff = subprocess.Popen(
        [
            "ffmpeg", "-y", "-loglevel", "error",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
            "-c:v", "libx264", "-preset", "fast", "-crf", "16",
            "-maxrate", "6800k", "-bufsize", "13600k",
            "-pix_fmt", "yuv420p", "-profile:v", "high", "-level", "4.1", str(out_seg),
        ],
        stdin=subprocess.PIPE,
    )
    dur = float(sc["dur"])
    for f in range(n):
        t = f / float(FPS)
        amp = env[min(len(env) - 1, g0 + f)]
        lbls, act = _caption_words_at(sc, t, dur)
        fr = render_single_scene_frame(bgs, rigs, i, t, dur, amp, lbls, act)
        if i > 0 and f < TRANS_FRAMES and prev_last is not None:
            fr = torn_paper_wipe(prev_last, fr, (f + 1) / float(TRANS_FRAMES + 1), i)
        ff.stdin.write(fr.tobytes())
    ff.stdin.close()
    if ff.wait() != 0:
        raise RuntimeError(f"FFmpeg failed on realistic scene {i}")
    return str(out_seg)


def main(argv=None) -> int:
    t0 = time.time()
    load_dotenv(REPO_ROOT / ".env")
    ap = argparse.ArgumentParser(description="Render Realistic Skinned-Mesh Animated Reel.")
    ap.add_argument("--work-dir", required=True)
    ap.add_argument("--assets-dir", required=True)
    ap.add_argument("--preview-only", action="store_true")
    ap.add_argument("--no-send", action="store_true")
    args = ap.parse_args(argv)

    work_dir = Path(args.work_dir).resolve()
    assets_dir = Path(args.assets_dir).resolve()
    tl = json.loads((work_dir / "timeline.json").read_text(encoding="utf-8"))
    scenes = tl["scenes"]
    wav_path = work_dir / "voice_track.wav"
    env = compute_audio_envelope(wav_path, fps=FPS)

    cum_t, prev_f = 0.0, 0
    frame_counts, start_frames = [], []
    for sc in scenes:
        start_frames.append(prev_f)
        cum_t += float(sc["dur"])
        cur_f = int(round(cum_t * FPS))
        frame_counts.append(max(1, cur_f - prev_f))
        prev_f = cur_f
    total_dur = sum(frame_counts) / float(FPS)

    if args.preview_only:
        bgs, rigs = _load_bgs_and_rigs(assets_dir)
        picks = [(3, 0.45), (5, 0.60), (7, 0.43), (11, 0.78), (12, 0.55), (13, 0.78)]
        grid = Image.new("RGB", (540 * 3, 960 * 2))
        for idx_k, (si, frac) in enumerate(picks):
            si = min(si, len(scenes) - 1)
            fi = min(frame_counts[si] - 1, max(TRANS_FRAMES + 1, int(frame_counts[si] * frac)))
            t = fi / float(FPS)
            dur = float(scenes[si]["dur"])
            amp = env[min(len(env) - 1, start_frames[si] + fi)]
            lbls, act = _caption_words_at(scenes[si], t, dur)
            im = render_single_scene_frame(bgs, rigs, si, t, dur, amp, lbls, act)
            r_i, c_i = divmod(idx_k, 3)
            grid.paste(im.resize((540, 960), Image.LANCZOS), (c_i * 540, r_i * 960))
        out_p = assets_dir / "realistic_preview_6.jpg"
        grid.save(out_p, quality=93)
        print(f"REALISTIC PREVIEW READY in {time.time() - t0:.1f}s -> {out_p}")
        return 0

    clips_dir = assets_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    tasks = [
        {
            "i": i, "sc": sc, "prev_sc": scenes[i - 1] if i > 0 else None,
            "n": frame_counts[i], "prev_n": frame_counts[i - 1] if i > 0 else 0,
            "g0": start_frames[i], "assets_dir": str(assets_dir),
            "clips_dir": str(clips_dir), "env": env,
        }
        for i, sc in enumerate(scenes)
    ]
    workers = min(6, os.cpu_count() or 4)
    with ProcessPoolExecutor(max_workers=workers) as ex:
        segs = list(ex.map(_render_segment_worker, tasks))

    concat_p = clips_dir / "concat.txt"
    concat_p.write_text("\n".join(f"file '{s}'" for s in segs) + "\n", encoding="utf-8")

    bgm_wav = assets_dir / "bgm_piano_strings.wav"
    mixed_wav = assets_dir / "voice_plus_bgm.wav"
    synthesize_emotional_bgm(total_dur, bgm_wav)
    subprocess.run(
        [
            "ffmpeg", "-y", "-loglevel", "error",
            "-i", str(wav_path), "-i", str(bgm_wav),
            "-filter_complex",
            "[0:a]volume=1.05[vo];[1:a]volume=0.15,afade=t=in:st=0:d=1.2,afade=t=out:st="
            + f"{max(1.0, total_dur - 1.8):.2f}:d=1.7[bg];[vo][bg]amix=inputs=2:duration=first:dropout_transition=0,alimiter=limit=0.95[aout]",
            "-map", "[aout]", "-ar", "48000", "-ac", "2", str(mixed_wav),
        ],
        check=True,
    )

    out_mp4 = assets_dir / "final_realistic_reel.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-loglevel", "error",
            "-f", "concat", "-safe", "0", "-i", str(concat_p), "-i", str(mixed_wav),
            "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", str(out_mp4),
        ],
        check=True,
    )
    print(f"REALISTIC ANIMATED REEL DONE ({total_dur:.2f}s) in {time.time() - t0:.1f}s -> {out_mp4}")

    if not args.no_send:
        token = os.environ["TELEGRAM_BOT_TOKEN"]
        chat_id = os.environ["TELEGRAM_USER_ID"]
        cap = (
            f"🔥 CINEMATIC REALISTIC ANIMATED — Virat Kohli (Ep 04)\n"
            f"{total_dur:.1f}s • Realistic Likeness + Smooth Skinned-Mesh Limbs, Blinks & Lip-Sync + Scoreboards & Emotional BGM"
        )
        with out_mp4.open("rb") as f:
            r = requests.post(
                f"https://api.telegram.org/bot{token}/sendVideo",
                data={"chat_id": chat_id, "caption": cap, "supports_streaming": "true",
                      "width": W, "height": H, "duration": int(round(total_dur))},
                files={"video": ("Jersey_Unfolded_04_Virat_Kohli_Realistic_Animated.mp4", f, "video/mp4")},
                timeout=240,
            )
        print("TELEGRAM:", r.status_code, r.json().get("ok"), r.json().get("description", ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
