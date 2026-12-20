"""Run the bot locally (Windows/Mac/Linux) without system ffmpeg/ffprobe.

Usage:
  python -m scripts.local_run listen [minutes]   # handle Telegram taps live (default 10 min)
  python -m scripts.local_run queue              # queue next Drive reel now (--force)
  python -m scripts.local_run trends             # run Trend Radar
Reads secrets from .env. Uses the ffmpeg binary bundled with `pip install imageio-ffmpeg`.
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)


def load_env(path: str = ".env") -> None:
    for line in open(path, encoding="utf-8-sig"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"'))
    sa = os.environ.get("GOOGLE_SERVICE_ACCOUNT_FILE")
    if sa and not os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON"):
        os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"] = open(sa, encoding="utf-8").read()


def ffmpeg_exe() -> str:
    import shutil
    if shutil.which("ffmpeg"):
        return "ffmpeg"
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def probe(path: str):
    from src import video
    import shutil
    if shutil.which("ffprobe"):
        return video.probe(path)
    err = subprocess.run([ffmpeg_exe(), "-i", path], capture_output=True, text=True).stderr
    d = re.search(r"Duration: (\d+):(\d+):([\d.]+)", err)
    v = re.search(r"Video: (\w+).*?, (\d{2,5})x(\d{2,5})", err)
    a = re.search(r"Audio: (\w+)", err)
    if not (d and v):
        raise ValueError("could not read video")
    return video.VideoInfo(os.path.getsize(path), int(d[1]) * 3600 + int(d[2]) * 60 + float(d[3]),
                           int(v[2]), int(v[3]), v[1], "mov,mp4", a[1] if a else None)


def transcode(src: str, dst: str) -> None:
    vf = ("scale='min(1080,iw)':'min(1920,ih)':force_original_aspect_ratio=decrease,"
          "pad='max(iw,ih*9/16)':'max(ih,iw*16/9)':(ow-iw)/2:(oh-ih)/2:color=black,"
          "scale='trunc(iw/2)*2':'trunc(ih/2)*2',setsar=1,fps=30")
    subprocess.run([ffmpeg_exe(), "-y", "-v", "error", "-i", src, "-vf", vf, "-c:v", "libx264",
                    "-preset", "superfast", "-crf", "24", "-maxrate", "2200k", "-bufsize", "4400k",
                    "-profile:v", "high", "-level", "4.0", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
                    "-movflags", "+faststart", dst], check=True, capture_output=True)


def build_ctx():
    from src.config import load_config
    from src.drive import DriveClient
    from src.instagram import InstagramClient
    from src.poll_job import Context
    from src.state import State
    from src.telegram import TelegramClient
    cfg = load_config()
    st = State.load(cfg.state_file)
    return Context(cfg=cfg, state=st, telegram=TelegramClient(cfg.telegram_token),
                   drive=DriveClient(cfg.google_sa_info),
                   ig_factory=lambda p: InstagramClient(p.ig_id, p.token, cfg.graph_version, host=cfg.graph_host),
                   probe=probe, transcode=transcode, save=lambda: st.save(cfg.state_file))


def listen(minutes: float = 10) -> None:
    from src.poll_job import process_updates
    log = logging.getLogger("listen")
    ctx = build_ctx()
    end = time.monotonic() + minutes * 60
    log.info("listening for Telegram taps for %.0f min (Ctrl+C to stop)", minutes)
    try:
        while time.monotonic() < end:
            ctx.seen.clear()
            try:
                process_updates(ctx, long_poll=min(25, max(1, int(end - time.monotonic()))))
            except Exception as exc:  # noqa: BLE001
                log.warning("poll error: %s", exc)
                time.sleep(3)
    finally:
        ctx.state.save(ctx.cfg.state_file)


def main() -> int:
    load_env()
    from src.log import setup_logging
    setup_logging()
    cmd = sys.argv[1] if len(sys.argv) > 1 else "listen"
    if cmd == "listen":
        listen(float(sys.argv[2]) if len(sys.argv) > 2 else 10)
    elif cmd == "queue":
        from src.queue_job import main as q
        return q(["--force"])
    elif cmd == "trends":
        from src.trends import main as t
        return t()
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
