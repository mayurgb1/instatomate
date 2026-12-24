"""Weekly multi-channel growth & retention report (Views, Reach, Replay Ratio, Saves, Shares).

Usage: python scripts/growth_check.py [--limit 10]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def main() -> int:
    load_dotenv(REPO_ROOT / ".env")
    ap = argparse.ArgumentParser(description="Show Reel Insights across all enabled channels.")
    ap.add_argument("--limit", type=int, default=10, help="Number of recent reels per channel")
    args = ap.parse_args()

    from src.config import load_config
    from src.instagram import InstagramClient

    cfg = load_config(str(REPO_ROOT / "config.yaml"))
    for page in cfg.active_pages.values():
        print(f"\n=== {page.name} ({page.key}) | quota={cfg.quota_for(page)}/day ===")
        if not (page.ig_id and page.token):
            print("  (skipped: missing IG credentials in .env)")
            continue
        ig = InstagramClient(page.ig_id, page.token, cfg.graph_version, host=cfg.graph_host)
        try:
            reels = ig.own_reel_insights(limit=args.limit)
        except Exception as exc:  # noqa: BLE001
            print(f"  ERROR: {exc}")
            continue
        if not reels:
            print("  (no reels published yet)")
            continue
        print(f"  {'DATE':10s} {'VIEWS':>7s} {'REACH':>7s} {'REPLAY':>6s} {'LIKES':>6s} {'CMTS':>5s} {'SAVES':>5s} {'SHARES':>6s}  HOOK")
        for m in sorted(reels, key=lambda x: int(x.get("views") or 0), reverse=True):
            dt = (m.get("timestamp") or "")[:10]
            views = int(m.get("views") or 0)
            reach = int(m.get("reach") or 0)
            replay = float(m.get("replay_x") or 0.0)
            likes = int(m.get("like_count") or 0)
            cmts = int(m.get("comments_count") or 0)
            saves = int(m.get("saved") or 0)
            shares = int(m.get("shares") or 0)
            hook_line = (m.get("caption") or "").strip().splitlines()[0][:48] if (m.get("caption") or "").strip() else ""
            print(f"  {dt:10s} {views:7,d} {reach:7,d} {replay:5.2f}x {likes:6,d} {cmts:5,d} {saves:5,d} {shares:6,d}  {hook_line}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
