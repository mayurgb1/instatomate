"""Step 2 (Antigravity run_workflow script): Full-Resolution Native 9:16 HD Panel Generator (5x sharper than 2x2 grids!).

Generates each scene as its own standalone 756x1344 (9:16) vertical artwork (5x more real pixels than a 348x624 2x2 tile!):
  - Phase 1 generates Master Panel 0 (`panels/p0.jpg`) first to lock the hero puppet's exact face, hair, outfit,
    die-cut border, brass rivets, and watercolor paper grain.
  - Phase 2 generates ONLY the unique panels actually used in `timeline.json` (in gentle pairs of 2 with backoff retry),
    passing `p0.jpg` as the strict visual character & style reference into every single panel!

Pass `Args={"work_dir": "<abs path to tools/puppet_reel/out>"}` when invoking via run_workflow.
"""
import asyncio
import json
import os
import shutil
from pathlib import Path

D = Path(args.get("work_dir") or os.path.join(WORKSPACES[0], "tools", "puppet_reel", "out"))
plan = json.loads((D / "plan.json").read_text(encoding="utf-8"))
tl_path = D / "timeline.json"
tl = json.loads(tl_path.read_text(encoding="utf-8")) if tl_path.exists() else plan

hero = plan["hero_desc"]
panels = sorted(plan["panels"], key=lambda x: int(x["idx"]))
panels_dir = D / "panels"
panels_dir.mkdir(parents=True, exist_ok=True)

# Remove any old grids.json so slice_render_send uses our crisp native full-res panels directly!
g_json = D / "grids.json"
if g_json.exists():
    g_json.unlink()

MOOD_TXT = {
    "NIGHT": "Lighting: deep dramatic indigo-purple starry night sky with tiny cream paper stars, crisp rim-light on puppet edges, emotional tense mood.",
    "GOLD": "Lighting: rich warm golden-hour amber-yellow sky with layered cream paper clouds and soft warm sunbeams, nostalgic/triumphant mood.",
    "STADIUM": "Lighting: electric night cricket stadium with glowing floodlight towers and colorful bokeh crowd dots behind, high-contrast blockbuster climax mood.",
}

STYLE = (
    "Generate ONE standalone full-frame vertical 9:16 illustration (SINGLE full-bleed scene — NOT a grid, NO split panels, NO borders!).\n\n"
    "ART STYLE (ultra-crisp, high-detail museum-grade craft): handcrafted 2D paper-cutout marionette puppet theater diorama "
    "built from layered textured heavy cold-pressed watercolor cardstock with crisp clean cream die-cut edges, realistic multi-layer "
    "paper drop shadows creating deep 3D stage parallax, and shiny round gold brass split-pin (brad) rivets at shoulders, elbows, and knees. "
    "Ultra-sharp foreground puppet and props in tack-sharp focus; richly layered, softly Gaussian-blurred paper buildings/stadium/trees "
    "in the background with a gentle cinematic dark edge vignette. "
    "COMPOSITION: Keep the main puppet and action framed cleanly inside the middle 30%–72% vertical band so top (21%) and bottom (75%) "
    "caption zones stay unobstructed. ABSOLUTELY NO text, letters, numbers, words, logos, or watermarks anywhere in the art!\n\n"
    f"LOCKED HERO CHARACTER SHEET (must match in every scene): {hero}\n"
)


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


def prompt_for_panel(p_idx, anchor_path=""):
    item = panels[min(p_idx, len(panels) - 1)]
    mood = MOOD_TXT.get(str(item.get("mood", "GOLD")).upper(), MOOD_TXT["GOLD"])
    ref_block = ""
    if anchor_path and p_idx != 0:
        ref_block = (
            f"\nSTRICT VISUAL REFERENCE: First inspect the master hero reference image at `{anchor_path}` and replicate "
            "the hero puppet's EXACT face shape, warm skin tone, eyebrows, hair/beard silhouette, cream die-cut outline thickness, "
            "gold brass rivet size, and textured watercolor cardstock look so both frames look shot on the exact same physical puppet stage!\n"
        )
    return (
        STYLE
        + ref_block
        + f"\nSCENE TO ILLUSTRATE (Panel {p_idx + 1}): {item['scene']}\n{mood}\n\n"
        "Reply ONLY with the saved absolute image file path."
    )


async def gen_panel_with_retry(p_idx, anchor_path=""):
    dest = panels_dir / f"p{p_idx}.jpg"
    for attempt in range(1, 6):
        r = await agent(
            prompt_for_panel(p_idx, anchor_path=anchor_path),
            schema={"type": "string"},
            role=f"HD Panel {p_idx:02d} (try {attempt})",
            type_name="image-generator",
        )
        src = extract_jpg(r)
        if src and os.path.exists(src):
            shutil.copy2(src, dest)
            log(f"PANEL_{p_idx:02d}|{dest}")
            return str(dest)
        log(f"PANEL_{p_idx:02d} try {attempt} hit 503/429, cooling {5 * attempt}s...")
        await asyncio.sleep(5 * attempt)
    return ""


# Determine exact unique panel indices used by timeline scenes (plus 0 as Master Anchor)
needed = sorted({int(sc.get("panel_idx", 0)) for sc in (tl.get("scenes") or [])})
if args.get("panels"):
    needed = sorted({int(x) for x in args["panels"]})
if 0 not in needed:
    needed = [0] + needed

phase("Phase 1: Generate Full-Res 9:16 Master Anchor Panel 0")
anchor_file = panels_dir / "p0.jpg"
anchor = str(anchor_file) if anchor_file.exists() and not args.get("regen_anchor", True) else ""
if not anchor:
    anchor = await gen_panel_with_retry(0, anchor_path="")
rest = [idx for idx in needed if idx != 0]

if rest:
    phase(f"Phase 2: Generate {len(rest)} Full-Res 9:16 HD Panels locked to Anchor Panel 0")
    for i in range(0, len(rest), 2):
        pair = rest[i : i + 2]
        await parallel(pair, lambda idx: gen_panel_with_retry(idx, anchor_path=anchor))

# Ensure all 0..15 slots exist (fill unused indices from nearest neighbor)
existing = [k for k in range(16) if (panels_dir / f"p{k}.jpg").exists()]
for k in range(16):
    pk = panels_dir / f"p{k}.jpg"
    if not pk.exists() and existing:
        nearest = min(existing, key=lambda e: abs(e - k))
        shutil.copy2(panels_dir / f"p{nearest}.jpg", pk)
