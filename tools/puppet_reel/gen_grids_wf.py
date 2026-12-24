"""Step 2 (Antigravity run_workflow script): Generate 4x 2x2 puppet grids (16 scenes) in gentle pairs with auto-retry.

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
    "SHARED ART STYLE (identical in all 4 sub-panels): handcrafted 2D paper-cutout puppet theater diorama on heavy "
    "cold-pressed watercolor paper texture with a soft dark edge vignette. Every character is a FLAT FRONT-FACING "
    "cardstock marionette with thin cream die-cut outlines, soft drop shadows, and visible round gold brass split-pin "
    "(brad) rivets at shoulders, elbows, and knees. Crisp foreground puppets; softly Gaussian-blurred paper buildings, "
    "cobblestone ground, and paper bushes behind. Simple stylized cute faces with dot eyes. Keep main puppets centered "
    "in the middle 34%-70% height band of EACH sub-panel so top/bottom text areas stay clear. "
    "ABSOLUTELY NO text, letters, numbers, labels, logos, or watermarks anywhere in any sub-panel!\n\n"
    f"HERO PUPPET (same character across all panels): {hero}\n"
)


def prompt_for_grid(g_idx):
    p = panels[g_idx * 4 : (g_idx + 1) * 4]

    def desc(item):
        m = MOOD_TXT.get(str(item.get("mood", "GOLD")).upper(), MOOD_TXT["GOLD"])
        return f"{item['scene']} {m}"

    return (
        STYLE + "\n"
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


async def gen_with_retry(g):
    for attempt in range(1, 6):
        r = await agent(
            prompt_for_grid(g),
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


grid_indices = args.get("grids") or [0, 1, 2, 3]
phase("Generate 4x 2x2 puppet grids (gentle pairs with auto-retry)")
mp_path = D / "grids.json"
out_map = json.loads(mp_path.read_text(encoding="utf-8")) if mp_path.exists() else {}

for i in range(0, len(grid_indices), 2):
    pair = grid_indices[i : i + 2]
    res_pair = await parallel(pair, lambda g: gen_with_retry(g))
    for g, p in zip(pair, res_pair):
        if p:
            out_map[str(g)] = p
    mp_path.write_text(json.dumps(out_map, indent=2), encoding="utf-8")
