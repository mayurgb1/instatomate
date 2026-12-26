"""Generate native 9:16 (768x1344 -> 1080x1920 lossless PNG) seamless hand-painted paper-cut
scenes for the v4 True Xerox Jemimah Reel using Cloudflare Workers AI `@cf/black-forest-labs/flux-2-dev`.

Uses `v4_scenes/p01.png` as `input_image_0` reference anchor so character face, LONG STRAIGHT
dark-brown hair, royal-blue '5' jersey, loose #130F0B charcoal ink linework, and warm watercolor
paper-cut texture stay LOCKED seamlessly across all 24 shots!

Usage:
    python tools/puppet_reel/gen_xerox_v4_scenes.py --only 10
    python tools/puppet_reel/gen_xerox_v4_scenes.py --range 2 24 --skip-existing
"""
from __future__ import annotations

import argparse
import base64
import io
import os
import sys
import time
from pathlib import Path

import requests
from dotenv import load_dotenv
from PIL import Image

HERE = Path(__file__).resolve().parent
WORK_DIR = HERE / "out" / "jemimah_xerox"
SCENES_DIR = WORK_DIR / "v4_scenes"
CF_MODEL = "@cf/black-forest-labs/flux-2-dev"

BASE_STYLE = (
    "Flat 2D hand-painted gouache watercolor paper-cutout editorial illustration on heavy cold-pressed "
    "cotton paper with warm analog paper grain across the entire image and slightly loose charcoal-black "
    "#130F0B hand-inked outlines. NO brass rivets, NO logos, NO brand swooshes, NO watermarks, NO text "
    "except digits explicitly asked for. Soft matte storybook palette, natural human head-to-body proportions. "
    "Keep the top 24% clean uncluttered backdrop for a banner overlay and bottom 18% uncluttered ground."
)

HERO_REF = (
    "The exact same young Indian woman cricketer from the reference image: natural warm medium-tan brown skin "
    "(matching the reference skin tone — NOT yellow or orange!), LONG STRAIGHT dark-brown center-parted hair "
    "falling straight past her shoulders (NOT wavy/curly), expressive dark eyebrows, loose charcoal ink outline."
)

SCENES: dict[int, tuple[str, bool]] = {
    1: (
        f"{BASE_STYLE} Tall slender full-length young Indian woman cricketer facing forward with both hands resting "
        "firmly on her hips, eyes tightly shut in quiet sorrow, upturned sad eyebrows, downturned mouth, long straight "
        "dark-brown center-parted hair past shoulders, royal-blue cricket jersey with thin orange V-collar and white '5', "
        "blue trousers. Moody matte steel-blue locker room behind with lockers, small hanging blue jersey on right, "
        "dark-brown wooden bench and red canvas kit bag with bat handle on left.",
        False,
    ),
    2: (
        f"{BASE_STYLE} Warm sunny nostalgic Indian neighborhood lane at golden morning. Pastel peach, mint, yellow, "
        "and blue plastered houses with tiny windows and a clothesline across midground. Dusty cream street below. "
        "LEFT: Cheerful 9-year-old Indian girl (younger version of the woman: warm tan skin, straight dark hair in two "
        "neat pigtails with red bands, bright yellow kurta and white leggings) bowling a small red cricket ball. "
        "RIGHT: Her two brothers (one in soft red shirt holding a wooden cricket bat, one in sky-blue shirt smiling). "
        "Open warm butter-yellow sky top 24%.",
        False,
    ),
    3: (
        f"{BASE_STYLE} Bright morning outdoor cricket practice nets ground. Clean pastel blue sky with soft white painted "
        "clouds above, leafy green trees behind wire-mesh net fence, emerald grass and pale sandy pitch. "
        "LEFT: Cheerful 9-year-old Indian girl in yellow kurta and white leggings (two neat dark pigtails) swinging a "
        "wooden cricket bat smiling. RIGHT: Her kind 40-year-old Indian father (warm brown skin, neat dark hair, thin "
        "mustache, teal polo shirt, dark trousers) tossing a red leather ball toward her proudly.",
        False,
    ),
    4: (
        f"{BASE_STYLE} Bright cheerful sunny park field. Crisp pastel sky-blue sky with soft fluffy painted white clouds "
        "(top 24% clean), green trees and faint white hockey goal net behind, bright painted green grass below. "
        "CENTER: Joyful 9-year-old Indian girl (yellow kurta, white leggings, two neat dark pigtails, big open smile) "
        "facing forward, happily raising an orange wooden hockey stick in her left hand and a wooden cricket bat in her right hand.",
        False,
    ),
    5: (
        f"{BASE_STYLE} {HERO_REF} Wearing a soft lavender-purple casual sweatshirt and muted navy jeans (no number). "
        "Standing on LEFT side of frame facing forward, shoulders slumped sadly, eyes glistening/squeezed shut in heartbreak "
        "(no blue painted teardrops). Cool muted slate-blue wall and floor. On the RIGHT side hangs a large cream paper "
        "clipboard sheet with a plain solid royal-blue top header bar (NO text!) and 6 horizontal gray blank rows, "
        "5 rows having green checkmarks on the right and the 4th row highlighted pale beige blank.",
        True,
    ),
    6: (
        f"{BASE_STYLE} {HERO_REF} Wearing a soft coral-orange training t-shirt and navy track pants (no number). "
        "Centered leaning slightly forward with fierce gritty determination, gripping a thick beige rope running back "
        "to a heavy dark rubber tire resting on wet green grass behind her. Overcast moody slate-blue stormy sky with "
        "dark painted clouds above (top 24% clean), muted dark green trees behind.",
        True,
    ),
    7: (
        f"{BASE_STYLE} {HERO_REF} Wearing plain royal-blue cricket jersey with orange collar, white '5', white batting pads "
        "and white gloves. Standing center smiling radiantly with pride, bat resting across left shoulder, waving warmly "
        "with right hand. Grand twilight stadium with wide vertical glowing warm pink-gold spotlight beam falling on her, "
        "soft blurred colorful polka-dot crowd tiers, green outfield, pale sandy pitch.",
        True,
    ),
    8: (
        f"{BASE_STYLE} {HERO_REF} Wearing plain royal-blue cricket jersey with orange collar, white '5', white batting pads "
        "and white gloves. Standing center shoulders slumped, holding wooden bat downward, deeply sad eyes and downturned mouth. "
        "Bright pastel light-blue daytime stadium sky (top 28% clean open sky left and right of her head!), colorful polka-dot "
        "crowd tiers, lush green outfield, sandy pitch.",
        True,
    ),
    9: (
        f"{BASE_STYLE} {HERO_REF} Wearing a bright yellow sleeveless substitute training bib over her royal-blue cricket jersey. "
        "Standing LEFT foreground facing forward, hurt sad eyes shut tightly (no painted tears), holding two cyan sports water "
        "bottles at waist height. Warm amber-gold late-afternoon stadium sky, blue dugout canopy behind left. Further back RIGHT "
        "stand three softly blurred teammates in royal-blue jerseys looking toward her. Polka-dot crowd, green outfield.",
        True,
    ),
    10: (
        f"{BASE_STYLE} {HERO_REF} Wearing a soft lavender-purple casual sweatshirt and muted dark jeans (no number). "
        "Standing full-length dead center facing forward, BOTH elbows bent inward and BOTH palms pressed gently against "
        "the sides of her temples/head in overwhelmed anxious stress while her long straight dark hair hangs naturally "
        "down past her shoulders (do NOT pull hair outward!). Deeply worried glistening eyes, sharply upturned inner "
        "eyebrows, small downturned mouth. Deep muted dusty indigo-purple wall behind with clean purple space around her head.",
        True,
    ),
    11: (
        f"{BASE_STYLE} {HERO_REF} Wearing a soft lavender-purple casual sweatshirt and dark jeans. "
        "Standing LEFT side of frame facing forward, holding a dark smartphone tightly to her right ear, eyes squeezed shut in quiet "
        "pain and sorrow (no painted tears). Quiet dark muted teal-blue bedroom at night; far LEFT wall has a small dark-blue paned "
        "window showing a soft glowing cream moon. Keep upper-RIGHT wall clean uncluttered teal-blue.",
        True,
    ),
    12: (
        f"{BASE_STYLE} {HERO_REF} Wearing plain royal-blue cricket jersey with orange collar and white '5'. "
        "Seated quietly dead center on a muted purple-brown wooden park bench, hands clasped on lap, eyes softly closed in sad relief "
        "(no painted tears). Seated warmly beside her on LEFT and RIGHT on the same bench are two caring Indian female teammates in "
        "plain royal-blue jerseys (one sleek ponytail, one double braids) looking toward her with gentle smiles. "
        "Rich muted magenta-plum twilight sky, dark leafy trees behind, deep green grass foreground.",
        True,
    ),
    13: (
        f"{BASE_STYLE} Atmospheric empty night cricket stadium right before a semifinal. Deep royal-indigo starry night sky, "
        "glowing pale cream full moon upper left, dual tall floodlight towers casting gentle warm beams, colorful painted "
        "polka-dot crowd tiers across midground, vibrant green outfield and pale sandy pitch stretching cleanly forward. NO people.",
        False,
    ),
    14: (
        f"{BASE_STYLE} Dramatic night cricket stadium under deep royal-indigo sky, cream moon, dual floodlights, colorful "
        "polka-dot crowd tiers, green outfield, sandy pitch. FOREGROUND: Three intimidating competitive rival female cricketers "
        "standing shoulder-to-shoulder facing forward, arms crossed confidently, stern fierce stares. Fair peach skin, blonde hair "
        "in tight sleek ponytails, bright yellow-gold cricket jerseys with green trim and matching yellow trousers (NO logos/text).",
        False,
    ),
    15: (
        f"{BASE_STYLE} Matte pastel teal-aqua tiled locker-room shower hallway (top 24% clean teal tiles). "
        "RIGHT: Closed tall cream wooden door with small brass round knob and tiny blank royal-blue rectangular nameplate (NO text!). "
        "LEFT: An anxious young Indian female teammate (warm brown skin, sleek dark high ponytail, plain royal-blue cricket jersey "
        "and blue trousers) leaning right with hand raised urgently knocking on the door, worried urgent expression.",
        False,
    ),
    16: (
        f"{BASE_STYLE} {HERO_REF} Wearing plain royal-blue cricket jersey with orange collar and white '5' (subtle wet hair ends). "
        "Matte steel-blue locker room with lockers across back and clean open wall space top-center above their heads. "
        "LEFT: Serious 44-year-old Indian male coach (short dark hair, trimmed beard, slate-blue collared polo shirt, dark trousers) "
        "gesturing urgently toward her speaking. RIGHT: The hero cricketer looking wide-eyed shocked and surprised, mouth slightly open.",
        True,
    ),
    17: (
        f"{BASE_STYLE} {HERO_REF} Wearing plain royal-blue cricket jersey with orange collar, white '5', white batting pads "
        "and gloves. Full-length center facing forward, left hand resting on hip, right hand holding wooden cricket bat resting "
        "at her side/shoulder, solemn determined expression. Dramatic warm magenta-pink-purple to fiery coral-amber sunset "
        "stadium sky (leave top 32% clean open pink-purple sky!). Directly behind the colorful polka-dot crowd tower TWO massive "
        "faceted hand-painted lavender-purple shadow mountains. Soft floodlights at far edges, green outfield, sandy pitch.",
        True,
    ),
    18: (
        f"{BASE_STYLE} {HERO_REF} Wearing plain royal-blue cricket jersey with orange collar, white '5', white batting pads "
        "and gloves. LEFT foreground, dynamic confident follow-through batting pose swinging wooden cricket bat diagonally across, "
        "joyful fierce smile. RIGHT midground: Fair-skinned blonde rival cricketer in bright yellow jersey turning in shocked surprise "
        "watching the shot. Deep indigo night stadium with moon, warm floodlights, polka-dot crowd, green grass and sandy pitch.",
        True,
    ),
    19: (
        f"{BASE_STYLE} {HERO_REF} Wearing plain royal-blue cricket jersey with orange collar, white '5', white batting pads "
        "and gloves. Standing LEFT-CENTER facing forward, left hand relaxed on hip, RIGHT arm raised high lifting wooden cricket bat "
        "straight skyward, huge radiant victorious smile. Glowing magenta-purple-rose twilight stadium sky (leave RIGHT-MID sky clean "
        "open purple-pink!), warm floodlights, polka-dot crowd, emerald outfield, sandy pitch.",
        True,
    ),
    20: (
        f"{BASE_STYLE} {HERO_REF} Wearing plain royal-blue cricket jersey with orange collar and white '5'. "
        "Joyous deep royal-indigo night stadium with colorful polka-dot crowd and warm floodlights (top 28% clean dark sky!). "
        "CENTER: Hero cricketer smiling wildly with BOTH arms raised high celebrating, flanked closely on LEFT and RIGHT by two "
        "jubilant teammates in plain royal-blue jerseys (one sleek ponytail, one double braids) raising arms happily.",
        True,
    ),
    21: (
        f"{BASE_STYLE} {HERO_REF} Wearing plain royal-blue cricket jersey with orange collar, white '5', white batting pads "
        "and gloves. Full-length proud hero standing dead center, left hand resting on hip, RIGHT arm raised high holding wooden "
        "cricket bat triumphantly to the right of her head, huge radiant victorious smile. Grand FULL-WIDTH glowing golden-yellow "
        "and royal-blue concentric marquee theater rainbow arch spanning EDGE-TO-EDGE across the entire width, studded with warm "
        "glowing cream lightbulbs along the golden bands, starry royal-blue sky above, warm golden stage floor underneath. NO text.",
        True,
    ),
    22: (
        f"{BASE_STYLE} {HERO_REF} Wearing plain royal-blue cricket jersey with orange collar and white '5'. "
        "LEFT-CENTER hero smiling warmly with emotional glistening eyes (no painted blue tears). "
        "RIGHT-CENTER: Her proud emotional 54-year-old Indian father (short neat silver-gray hair, warm brown skin, crisp off-white "
        "casual shirt, dark trousers) standing close beside her with his arm lovingly draped around her shoulder smiling tenderly "
        "(no painted blue tears). Warm glowing magenta-pink-amber sunset stadium behind, polka-dot crowd, green outfield, sandy pitch.",
        True,
    ),
    23: (
        f"{BASE_STYLE} {HERO_REF} Wearing plain royal-blue cricket jersey with orange collar and white '5'. "
        "Standing dead center smiling radiantly, holding a shiny gleaming golden World Cup championship trophy symmetrically with "
        "BOTH hands at chest height. Flanked on LEFT and RIGHT by two cheering teammates in plain royal-blue jerseys (one ponytail, "
        "one double braids) raising arms happily. Celebratory deep indigo night stadium, floodlights, polka-dot crowd, top 28% clean sky.",
        True,
    ),
    24: (
        f"{BASE_STYLE} {HERO_REF} Wearing plain royal-blue cricket jersey with orange collar and white '5'. "
        "Full-length centered facing forward, BOTH arms stretched warmly wide open in serene peaceful triumph, soft gentle hopeful "
        "smile. Quiet poetic weathered wooden pier boardwalk stretching forward over calm muted blue painted ocean waves with gentle "
        "hand-painted ripples. Soft muted dusty-mauve twilight fading gracefully into a warm pale-gold horizon glow right behind her "
        "shoulders and head (top 30% serene uncluttered mauve twilight sky — NO harsh neon orange, NO text!).",
        True,
    ),
}


def resize_cover_png(raw_bytes: bytes, dest: Path, tw: int = 1080, th: int = 1920) -> Path:
    im = Image.open(io.BytesIO(raw_bytes)).convert("RGB")
    sc = max(tw / im.width, th / im.height)
    im = im.resize((int(round(im.width * sc)), int(round(im.height * sc))), Image.LANCZOS)
    ox = (im.width - tw) // 2
    oy = (im.height - th) // 2
    im = im.crop((ox, oy, ox + tw, oy + th))
    im.save(dest, format="PNG")
    return dest


def generate_cf_flux2(acc: str, tok: str, shot_idx: int, ref_jpeg_bytes: bytes | None) -> Path:
    prompt, use_ref = SCENES[shot_idx]
    hdr = {"Authorization": f"Bearer {tok}"}
    url = f"https://api.cloudflare.com/client/v4/accounts/{acc}/ai/run/{CF_MODEL}"
    last_err = ""

    # Try with input_image_0 reference when requested; fall back cleanly if API rejects field
    for try_ref in ([True, False] if (use_ref and ref_jpeg_bytes) else [False]):
        for attempt in range(3):
            if try_ref and ref_jpeg_bytes:
                files = {
                    "prompt": (None, prompt),
                    "width": (None, "768"),
                    "height": (None, "1344"),
                    "steps": (None, "24"),
                    "input_image_0": ("ref.jpg", ref_jpeg_bytes, "image/jpeg"),
                }
            else:
                files = {
                    "prompt": (None, prompt),
                    "width": (None, "768"),
                    "height": (None, "1344"),
                    "steps": (None, "24"),
                }
            try:
                r = requests.post(url, headers=hdr, files=files, timeout=120)
            except requests.RequestException as exc:
                last_err = str(exc)
                time.sleep(2.5 * (attempt + 1))
                continue
            if r.status_code == 200:
                ct = (r.headers.get("content-type") or "").lower()
                raw = r.content if ct.startswith("image/") else base64.b64decode(r.json()["result"]["image"])
                out_p = SCENES_DIR / f"p{shot_idx:02d}.png"
                resize_cover_png(raw, out_p, 1080, 1920)
                return out_p
            last_err = f"HTTP {r.status_code}: {r.text[:220]}"
            if r.status_code == 400 and try_ref:
                print(f"  [S{shot_idx:02d}] input_image_0 rejected ({r.text[:100]}), falling back to text-only", flush=True)
                break
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(3.0 * (attempt + 1))
                continue
            break
    raise RuntimeError(f"S{shot_idx:02d} failed: {last_err}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", type=int, default=0)
    ap.add_argument("--range", nargs=2, type=int, default=None)
    ap.add_argument("--skip-existing", action="store_true")
    args = ap.parse_args()

    load_dotenv(HERE.parents[1] / ".env")
    acc = os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip()
    tok = os.getenv("CLOUDFLARE_API_TOKEN", "").strip()
    if not acc or not tok:
        raise SystemExit("CLOUDFLARE_ACCOUNT_ID / CLOUDFLARE_API_TOKEN missing")

    SCENES_DIR.mkdir(parents=True, exist_ok=True)
    # Seed p01.png directly from our already-verified p01_flux-2-dev.png if present!
    p01_seed = WORK_DIR / "p01_flux-2-dev.png"
    p01_dst = SCENES_DIR / "p01.png"
    if p01_seed.exists() and not p01_dst.exists():
        resize_cover_png(p01_seed.read_bytes(), p01_dst, 1080, 1920)
        print(f"[SEED] Copied verified p01_flux-2-dev.png -> {p01_dst.name}")

    if args.only:
        targets = [args.only]
    elif args.range:
        targets = list(range(args.range[0], args.range[1] + 1))
    else:
        targets = list(range(1, 25))

    ref_bytes = None
    if p01_dst.exists():
        im = Image.open(p01_dst).convert("RGB")
        im.thumbnail((512, 896), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=88)
        ref_bytes = buf.getvalue()

    for s in targets:
        out_p = SCENES_DIR / f"p{s:02d}.png"
        if args.skip_existing and out_p.exists():
            print(f"[SKIP] p{s:02d}.png exists", flush=True)
            continue
        t0 = time.time()
        p = generate_cf_flux2(acc, tok, s, ref_bytes)
        print(f"[OK] S{s:02d} -> {p.name} ({p.stat().st_size/1024:.0f} KB, {time.time()-t0:.1f}s)", flush=True)
        if s == 1:
            im = Image.open(p).convert("RGB")
            im.thumbnail((512, 896), Image.LANCZOS)
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=88)
            ref_bytes = buf.getvalue()
        time.sleep(0.4)
    return 0


if __name__ == "__main__":
    sys.exit(main())
