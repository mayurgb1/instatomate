"""Step 2 (Animated Marionette Engine): Generate 5 empty layered paper-theater stage backdrops (9:16)
+ 6 two-pose (#00FF00 chroma-green, 16:9) cricketer likeness puppet sprite sheets!

Reads `<work_dir>/anim_spec.json` containing:
  - `cricketer_name` & `likeness_desc`
  - `anchor_sprite` (optional pre-existing 2-pose sprite sheet path for facial likeness lock)
  - `stages`: list of {id, mood, desc}
  - `sprites`: list of {id, outfit_age, pose_a, pose_b}
"""
import asyncio
import json
import os
import shutil
from pathlib import Path

D = Path(args["work_dir"])
spec = json.loads((D / "anim_spec.json").read_text(encoding="utf-8"))
stages_dir = D / "stages"
sprites_dir = D / "sprites"
stages_dir.mkdir(parents=True, exist_ok=True)
sprites_dir.mkdir(parents=True, exist_ok=True)

hero_name = spec["cricketer_name"]
likeness = spec["likeness_desc"]


def resolve_saved_path(p: str) -> str:
    s = (p or "").strip().strip("`\"'")
    if s and os.path.exists(s):
        return s
    bname = os.path.basename(s)
    if not bname:
        return ""
    brain = Path.home() / ".gemini" / "antigravity" / "brain"
    if brain.exists():
        for root, _, files in os.walk(brain):
            if bname in files:
                return os.path.join(root, bname)
    return ""


def extract_jpg(res_txt):
    for ln in (res_txt or "").splitlines():
        s = ln.strip().strip("`\"'")
        if s.lower().endswith((".jpg", ".jpeg", ".png")) and ("\\" in s or "/" in s):
            rp = resolve_saved_path(s)
            if rp:
                return rp
    return ""


def stage_prompt(st: dict) -> str:
    return (
        "Generate ONE vertical 9:16 EMPTY 2D paper-cutout puppet theater stage backdrop diorama (NO people, NO characters, "
        "NO puppets in the foreground — completely empty center stage floor ready for a puppet to stand on!).\n\n"
        "CRAFT STYLE: museum-grade layered cold-pressed watercolor paper diorama with subtle dark paper theater curtains framing "
        "the very top corners, crisp wooden/earthy paper stage floor in the bottom 25%, softly Gaussian-blurred layered paper "
        "architecture/scenery behind for cinematic depth-of-field, and a soft dark edge vignette. "
        "ABSOLUTELY NO people, NO characters, NO text, NO letters, NO numbers, NO logos!\n\n"
        f"STAGE SETTING: {st['desc']}\n"
        f"MOOD & LIGHTING: {st['mood']}\n\n"
        "Reply ONLY with the saved absolute image file path."
    )


def sprite_prompt(sp: dict, anchor_path: str = "") -> str:
    ref_line = ""
    if anchor_path and os.path.exists(anchor_path):
        ref_line = (
            f"FACIAL LIKENESS & CRAFT REFERENCE: Inspect `{anchor_path}` first — keep the EXACT same unmistakable caricature "
            f"facial bone structure, eyes, eyebrows, nose, cream-white die-cut paper border thickness, gold brass split-pin "
            "rivets, and watercolor cardstock craft style (adjusting only age/beard/outfit as specified below)!\n\n"
        )
    return (
        "Generate ONE 16:9 landscape character sprite-sheet image on a PURE FLAT SOLID BRIGHT CHROMA-GREEN background "
        "(#00FF00, uniform studio green with zero gradients, zero floor, zero scenery, zero cast shadows on the green, zero text) "
        f"showing TWO full-body front-facing 2D paper-cutout marionette poses side-by-side of Indian cricketer {hero_name.upper()}:\n\n"
        + ref_line
        + "CHARACTER LIKENESS & PAPER MARIONETTE CRAFT (must be 100% identical between Left and Right poses):\n"
        "- Handcrafted 2D flat cold-pressed watercolor cardstock marionette puppet with a crisp thick cream-white die-cut paper "
        "outline around the entire silhouette (including props) and shiny round gold brass split-pin (brad) rivets at shoulders, "
        "elbows, wrists, hips, and knees.\n"
        f"- Unmistakable stylized caricature likeness of {hero_name}: {likeness}\n"
        f"- THIS SCENE'S AGE & OUTFIT (zero logos, zero text, zero numbers): {sp['outfit_age']}\n\n"
        "TWO WELL-SEPARATED FULL-BODY POSES SIDE-BY-SIDE ON PURE #00FF00 GREEN (head-to-shoes fully visible, generous green gap "
        "down the exact middle X=50% so Left and Right poses NEVER touch or overlap!):\n"
        f"- LEFT HALF (POSE A): {sp['pose_a']}\n"
        f"- RIGHT HALF (POSE B — distinct animated movement of arms/head/expression/prop!): {sp['pose_b']}\n\n"
        "STRICT RULES: Pure flat uniform #00FF00 green background ONLY. Zero text, zero floor shadow on green, zero overlap across center X=50%. "
        "Reply ONLY with the saved absolute image file path."
    )


async def run_with_retry(prompt_txt: str, dest: Path, label: str) -> str:
    if dest.exists() and dest.stat().st_size > 15_000:
        log(f"CACHED|{label}|{dest}")
        return str(dest)
    for attempt in range(1, 9):
        r = await agent(
            prompt_txt,
            schema={"type": "string"},
            role=f"{label} (try {attempt})",
            type_name="image-generator",
        )
        src = extract_jpg(r)
        if src and os.path.exists(src):
            shutil.copy2(src, dest)
            log(f"OK|{label}|{dest}")
            return str(dest)
        wait_s = min(35, 7 * attempt)
        log(f"RETRY|{label} try {attempt} hit 503, cooling {wait_s}s...")
        await asyncio.sleep(wait_s)
    raise RuntimeError(f"Failed to generate {label} after 8 attempts")


# Check or generate anchor sprite first so all other sprites lock to its exact caricature craft!
anchor_path = spec.get("anchor_sprite", "")
sprites = list(spec["sprites"])
if not (anchor_path and os.path.exists(anchor_path)) and sprites:
    phase("Phase 1: Generate Master Caricature Likeness Anchor Sprite")
    first_sp = sprites[0]
    anchor_path = await run_with_retry(
        sprite_prompt(first_sp, ""), sprites_dir / f"{first_sp['id']}.jpg", f"Anchor {first_sp['id']}"
    )

# Build uncached work items (stages + remaining sprites) and pace gently (1-at-a-time if <=4 items, else pairs)
jobs = []
for st in spec["stages"]:
    st_dest = stages_dir / f"{st['id']}.jpg"
    if not (st_dest.exists() and st_dest.stat().st_size > 15_000):
        jobs.append(("stage", st, st_dest, f"Stage {st['id']}"))
for sp in sprites:
    p_dest = sprites_dir / f"{sp['id']}.jpg"
    if not (p_dest.exists() and p_dest.stat().st_size > 15_000):
        jobs.append(("sprite", sp, p_dest, f"Sprite {sp['id']}"))

batch_sz = 1 if len(jobs) <= 4 else 2
phase(f"Phase 2: Generate {len(jobs)} Remaining Stages & 2-Pose Animated Sprites (batch={batch_sz})")
for i in range(0, len(jobs), batch_sz):
    chunk = jobs[i : i + batch_sz]
    await parallel(
        chunk,
        lambda item: run_with_retry(
            stage_prompt(item[1]) if item[0] == "stage" else sprite_prompt(item[1], anchor_path),
            item[2],
            item[3],
        ),
    )
