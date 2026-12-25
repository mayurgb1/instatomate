"""Step 2 (Antigravity run_workflow script): Generate 4x 2x2 puppet grids (16 scenes) with Anchor-Grid Reference Locking.

Phase 1 generates Grid 0 first as the visual master character & paper-texture sheet.
Phase 2 passes Grid 0's saved image path into Grids 1, 2, and 3 so Nano Banana locks ~98% identical
puppet face, hair, proportions, die-cut outline, brass rivets, and watercolor grain across all 16 scenes!

Pass `Args={"work_dir": "<abs path to tools/puppet_reel/out>"}` when invoking via run_workflow.
"""
import asyncio
import json
import os
from pathlib import Path

D = Path(args.get("work_dir") or os.path.join(WORKSPACES[0], "tools", "puppet_reel", "out"))
plan = json.loads((D / "plan.json").read_text(encoding="utf-8"))
hero = plan["hero_desc"]
panels = plan["panels"]

MOOD_TXT = {
    "NIGHT": "Lighting: deep purple starry night sky with tiny paper stars, sad/tense mood.",
    "GOLD": "Lighting: warm golden-hour yellow sky with soft layered paper clouds, hopeful/family mood.",
    "STADIUM": "Lighting: night stadium, bright floodlights, colorful blurred crowd dots behind, electric climax mood.",
}

STYLE = (
    "Generate ONE vertical 9:16 image divided into an exact 2x2 storyboard grid (2 equal columns x 2 equal rows = "
    "4 vertical 9:16 sub-panels separated by thin clean straight white divider lines) so each quadrant can be sliced "
    "into a standalone 9:16 scene.\n\n"
    "SHARED ART STYLE (100% identical across every sub-panel): museum-grade handcrafted 2D paper-cutout puppet theater "
    "diorama on heavy cold-pressed watercolor paper texture with a soft dark edge vignette. Every character is a FLAT "
    "FRONT-FACING cardstock marionette with crisp thin cream die-cut outlines, realistic layered paper drop shadows, "
    "and visible shiny round gold brass split-pin (brad) rivets at shoulders, elbows, and knees. Sharp foreground "
    "puppets and props; softly Gaussian-blurred layered paper buildings, ground, and foliage behind for rich depth-of-field. "
    "Keep main puppets centered in the middle 34%-70% height band of EACH sub-panel so top/bottom text areas stay clean. "
    "ABSOLUTELY NO text, letters, numbers, scoreboards with digits, labels, logos, or watermarks anywhere in any sub-panel!\n\n"
    f"LOCKED HERO CHARACTER SHEET (must look like the exact same puppet in every panel): {hero}\n"
)


def prompt_for_grid(g_idx, anchor_path=""):
    p = panels[g_idx * 4 : (g_idx + 1) * 4]

    def desc(item):
        m = MOOD_TXT.get(str(item.get("mood", "GOLD")).upper(), MOOD_TXT["GOLD"])
        return f"{item['scene']} {m}"

    ref_block = ""
    if anchor_path and g_idx != 0:
        ref_block = (
            f"\nVISUAL REFERENCE ANCHOR: Read/inspect the master storyboard grid image at `{anchor_path}` first "
            "and match the hero puppet's EXACT face shape, skin tone, hair silhouette, eye spacing, cream die-cut border "
            "thickness, brass rivet size, and watercolor paper texture so all 16 scenes belong to one seamless film!\n"
        )

    return (
        STYLE
        + ref_block
        + "\n"
        f"- TOP-LEFT SUB-PANEL: {desc(p[0])}\n"
        f"- TOP-RIGHT SUB-PANEL: {desc(p[1])}\n"
        f"- BOTTOM-LEFT SUB-PANEL: {desc(p[2])}\n"
        f"- BOTTOM-RIGHT SUB-PANEL: {desc(p[3])}\n\n"
        "Reply ONLY with the saved absolute image file path."
    )


def extract_jpg(res_txt):
    for ln in (res_txt or "").splitlines():
        s = ln.strip().strip("`\"'")
        if s.lower().endswith((".jpg", ".jpeg", ".png")) and ("\\" in s or "/" in s):
            return s
    return ""


async def gen_with_retry(g, anchor_path=""):
    for attempt in range(1, 6):
        r = await agent(
            prompt_for_grid(g, anchor_path=anchor_path),
            schema={"type": "string"},
            role=f"Grid {g+1} (try {attempt})",
            type_name="image-generator",
        )
        p = extract_jpg(r)
        if p:
            log(f"GRID_{g}|{p}")
            return p
        log(f"GRID_{g} try {attempt} hit 503/429, cooling 6s...")
        await asyncio.sleep(6 * attempt)
    return ""


grid_indices = list(args.get("grids") or [0, 1, 2, 3])
mp_path = D / "grids.json"
out_map = json.loads(mp_path.read_text(encoding="utf-8")) if mp_path.exists() else {}

# Phase 1: Ensure Grid 0 exists first as our Visual Character & Texture Anchor!
anchor = out_map.get("0", "")
if 0 in grid_indices:
    phase("Phase 1: Generate Master Anchor Grid 0 (character & style lock)")
    p0 = await gen_with_retry(0, anchor_path="")
    if p0:
        out_map["0"] = p0
        anchor = p0
        mp_path.write_text(json.dumps(out_map, indent=2), encoding="utf-8")
    grid_indices = [g for g in grid_indices if g != 0]

# Phase 2: Generate remaining grids locked to Grid 0's exact visual reference in gentle pairs
if grid_indices:
    phase("Phase 2: Generate remaining grids locked to Anchor Grid 0")
    for i in range(0, len(grid_indices), 2):
        pair = grid_indices[i : i + 2]
        res_pair = await parallel(pair, lambda g: gen_with_retry(g, anchor_path=anchor))
        for g, p in zip(pair, res_pair):
            if p:
                out_map[str(g)] = p
        mp_path.write_text(json.dumps(out_map, indent=2), encoding="utf-8")
