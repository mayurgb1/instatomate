"""End-to-end 100% cloud puppet reel producer for GitHub Actions (zero laptop needed).

Pipeline:
  1. Growth Analyst picks next unproduced cricket hero from channel_memory.json
  2. Agent 2 + 3 (team_studio.py write-script) writes Hinglish delayed-reveal script + caption
  3. Agent 4a (plan_and_voice.py) builds 16-panel plan + Charon Gemini TTS + timestamp alignment
  4. Agent 4b (cloud_art.py) renders 16 panels via Cloudflare Workers AI (FLUX.1-schnell free tier)
  5. Agent 5a (slice_render_send.py --no-send) renders 1080x1920 @ 30fps H.264/AAC MP4
  6. Agent 5b (team_studio.py qa-and-record) runs ffprobe QA, standardizes filename, updates memory

Usage:
    python tools/puppet_reel/cloud_produce.py --work-dir /tmp/cloud_ep [--page page2]
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from dotenv import load_dotenv

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _run(cmd: list[str], env: dict | None = None) -> None:
    print("RUN:", " ".join(str(c) for c in cmd), flush=True)
    subprocess.run(cmd, cwd=str(REPO_ROOT), env=env, check=True)


def produce_one_cloud_reel(work_dir: Path, page_key: str = "page2") -> dict:
    load_dotenv(REPO_ROOT / ".env")
    from tools.puppet_reel.team_studio import MEMORY_PATH, _load_json, compute_buffer_plan

    memory = _load_json(MEMORY_PATH, {})
    plan = compute_buffer_plan(memory, queue_count=0)
    recs = plan.get("recommended") or []
    if not recs:
        raise RuntimeError("No unproduced heroes left in channel_memory.json backlog")

    pick = recs[0]
    hero = str(pick["hero"])
    hook_seed = str(pick.get("hook_seed") or "")
    ep = int(plan["next_episode_number"])

    work_dir = Path(work_dir).resolve()
    ep_dir = work_dir / f"out_ep{ep:02d}"
    ready_dir = work_dir / f"ready_ep{ep:02d}"
    ep_dir.mkdir(parents=True, exist_ok=True)
    ready_dir.mkdir(parents=True, exist_ok=True)

    py = sys.executable
    env = os.environ.copy()

    # 1. Scriptwriter + Retention Critic
    _run([
        py, str(HERE / "team_studio.py"), "write-script",
        "--hero", hero, "--angle", hook_seed, "--out", str(ep_dir),
    ], env=env)
    brief = json.loads((ep_dir / "brief.json").read_text(encoding="utf-8"))
    hook_line = str(brief.get("hook_line") or hook_seed)

    # 2. Director Plan + Charon Voiceover + Timestamp Alignment
    _run([
        py, str(HERE / "plan_and_voice.py"),
        "--script", str(ep_dir / "script.txt"),
        "--page", page_key,
        "--work-dir", str(ep_dir),
    ], env=env)

    # 3. 16 Puppet Panels via Cloudflare Workers AI (FLUX.1-schnell)
    _run([
        py, str(HERE / "cloud_art.py"),
        "--work-dir", str(ep_dir),
    ], env=env)

    # 4. Parallel Video Renderer (no Telegram spam; caller publishes directly)
    _run([
        py, str(HERE / "slice_render_send.py"),
        "--work-dir", str(ep_dir),
        "--page", page_key,
        "--no-send",
    ], env=env)

    # 5. QA + Standardized Naming + Channel Memory Update
    _run([
        py, str(HERE / "team_studio.py"), "qa-and-record",
        "--mp4", str(ep_dir / "final_puppet_reel.mp4"),
        "--caption", str(ep_dir / "caption.txt"),
        "--hero", hero,
        "--episode", str(ep),
        "--hook", hook_line,
        "--out-dir", str(ready_dir),
    ], env=env)

    mp4s = sorted(ready_dir.glob("*.mp4"))
    if not mp4s:
        raise RuntimeError(f"QA succeeded but no MP4 found in {ready_dir}")
    mp4_path = mp4s[0]
    txt_path = mp4_path.with_suffix(".txt")
    cap_text = txt_path.read_text(encoding="utf-8").strip() if txt_path.exists() else ""

    return {
        "episode": ep,
        "hero": hero,
        "hook_line": hook_line,
        "mp4_path": str(mp4_path),
        "caption_path": str(txt_path) if txt_path.exists() else "",
        "caption_text": cap_text,
        "filename": mp4_path.name,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Produce one complete reel in the cloud via Cloudflare Workers AI")
    ap.add_argument("--work-dir", required=True)
    ap.add_argument("--page", default="page2")
    args = ap.parse_args(argv)
    res = produce_one_cloud_reel(Path(args.work_dir), page_key=args.page)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
