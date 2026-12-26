"""Cloud serverless puppet art generator via Cloudflare Workers AI (FLUX.1-schnell free tier).

Generates 16 vertical-framed 1080x1920 paper-cutout marionette panels into `<work-dir>/panels/p0.jpg..p15.jpg`
so GitHub Actions can produce complete reels even when the laptop is off.

Env vars required:
    CLOUDFLARE_ACCOUNT_ID
    CLOUDFLARE_API_TOKEN

Usage:
    python tools/puppet_reel/cloud_art.py --work-dir tools/puppet_reel/out_ep03
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import math
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests
from dotenv import load_dotenv
from PIL import Image, ImageFilter

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
W, H = 1080, 1920
MODEL = "@cf/black-forest-labs/flux-1-schnell"

MOOD_TXT = {
    "NIGHT": "bright luminous pastel royal-indigo night watercolor paper sky with cream paper stars and warm golden lamp glow, high contrast.",
    "GOLD": "bright sunlit pastel cream-amber watercolor paper sky with clean layered paper clouds and vibrant emerald grass.",
    "STADIUM": "bright pastel-navy stadium watercolor paper backdrop with golden floodlights, vibrant green pitch, and colorful crowd dots.",
}


def cover(img: Image.Image, w: int = W, h: int = H) -> Image.Image:
    s = max(w / img.width, h / img.height)
    img = img.resize((math.ceil(img.width * s), math.ceil(img.height * s)), Image.LANCZOS)
    x, y = (img.width - w) // 2, (img.height - h) // 2
    return img.crop((x, y, x + w, y + h))


def build_panel_prompt(hero_desc: str, panel: dict) -> str:
    mood = MOOD_TXT.get(str(panel.get("mood", "GOLD")).upper(), MOOD_TXT["GOLD"])
    scene = str(panel.get("scene") or "").strip()
    return (
        "Handcrafted 2D paper-cutout puppet theater diorama on bright clean pastel cold-pressed watercolor paper texture "
        "with minimalist uncluttered stage props. Every character is a flat front-facing cardstock marionette with thin "
        "cream die-cut outlines, soft drop shadows, and visible round gold brass split-pin brad rivets at shoulders, "
        "elbows, and knees. Crisp foreground puppet; softly blurred paper buildings, cobblestone ground, and bushes behind. "
        "Simple stylized cute face with expressive caricature likeness (NOT generic dot eyes!). "
        "Tall vertical framing: keep the entire puppet and key props tightly centered inside the middle 50% width "
        "and middle 34%-70% height band with generous open sky above and ground below. "
        "No text, no letters, no numbers, no logos, no watermarks. "
        f"Hero puppet: {hero_desc}. "
        f"Scene: {scene} "
        f"Lighting: {mood}"
    )


def _decode_cf_image(resp: requests.Response) -> Image.Image:
    ctype = (resp.headers.get("content-type") or "").lower()
    if ctype.startswith("image/"):
        return Image.open(io.BytesIO(resp.content)).convert("RGB")
    data = resp.json()
    if not data.get("success", False):
        raise RuntimeError(f"Cloudflare AI error: {str(data.get('errors', data))[:200]}")
    b64 = (data.get("result") or {}).get("image") or ""
    if not b64:
        raise RuntimeError(f"Cloudflare AI returned empty image payload: {str(data)[:200]}")
    raw = base64.b64decode(b64)
    return Image.open(io.BytesIO(raw)).convert("RGB")


def generate_one_panel(
    account_id: str,
    api_token: str,
    hero_desc: str,
    panel: dict,
    out_path: Path,
    *,
    steps: int = 6,
    session: requests.Session | None = None,
) -> Path:
    idx = int(panel.get("idx", 0))
    url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/{MODEL}"
    headers = {
        "Authorization": f"Bearer {api_token}",
        "Content-Type": "application/json",
    }
    payload = {
        "prompt": build_panel_prompt(hero_desc, panel),
        "steps": steps,
    }
    s = session or requests.Session()
    last_err = ""
    for attempt in range(1, 4):
        try:
            r = s.post(url, headers=headers, json=payload, timeout=90)
            if r.status_code == 200:
                img = _decode_cf_image(r)
                framed = cover(img, W, H).filter(ImageFilter.UnsharpMask(radius=1.3, percent=75, threshold=2))
                framed.save(out_path, quality=94)
                return out_path
            last_err = f"HTTP {r.status_code}: {r.text[:200]}"
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(2.5 * (2 ** (attempt - 1)))
                continue
            break
        except Exception as exc:  # noqa: BLE001
            last_err = str(exc)
            time.sleep(2.0 * attempt)
    raise RuntimeError(f"Panel {idx} failed after retries: {last_err}")


def generate_all_panels(work_dir: Path, account_id: str, api_token: str, *, max_workers: int = 4) -> list[Path]:
    plan = json.loads((work_dir / "plan.json").read_text(encoding="utf-8"))
    hero = str(plan.get("hero_desc") or "").strip()
    panels = sorted(plan.get("panels") or [], key=lambda x: int(x.get("idx", 0)))[:16]
    while len(panels) < 16 and panels:
        panels.append(dict(panels[-1], idx=len(panels)))

    panels_dir = work_dir / "panels"
    panels_dir.mkdir(parents=True, exist_ok=True)
    succeeded: dict[int, Path] = {}
    errors: dict[int, str] = {}

    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        futs = {
            ex.submit(
                generate_one_panel, account_id, api_token, hero, p, panels_dir / f"p{idx}.jpg"
            ): idx
            for idx, p in enumerate(panels)
        }
        for fut in as_completed(futs):
            idx = futs[fut]
            try:
                succeeded[idx] = fut.result()
                print(f"CLOUD PANEL {idx:02d}/15 OK")
            except Exception as exc:  # noqa: BLE001
                errors[idx] = str(exc)
                print(f"CLOUD PANEL {idx:02d}/15 FAILED: {exc}")

    if len(succeeded) < 8:
        raise RuntimeError(f"Too few Cloudflare panels succeeded ({len(succeeded)}/16): {errors}")

    # Fill any isolated missing panel from nearest succeeded neighbor so rendering never crashes
    ok_indices = sorted(succeeded.keys())
    out_paths: list[Path] = []
    for idx in range(16):
        dest = panels_dir / f"p{idx}.jpg"
        if idx not in succeeded:
            nearest = min(ok_indices, key=lambda e: abs(e - idx))
            dest.write_bytes(succeeded[nearest].read_bytes())
        out_paths.append(dest)
    return out_paths


def main(argv=None) -> int:
    load_dotenv(REPO_ROOT / ".env")
    ap = argparse.ArgumentParser(description="Generate 16 puppet panels via Cloudflare Workers AI (FLUX.1-schnell)")
    ap.add_argument("--work-dir", required=True)
    args = ap.parse_args(argv)

    account_id = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
    api_token = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
    if not account_id or not api_token:
        raise SystemExit("CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN must be set")

    out = generate_all_panels(Path(args.work_dir).resolve(), account_id, api_token)
    print(f"CLOUD ART DONE: {len(out)} panels saved in {Path(args.work_dir).resolve() / 'panels'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
