"""Prepare a reel BEFORE its approval card is sent: download once, check it with ffprobe,
convert to Instagram-safe H.264/AAC if needed, and keep the ready file on the runner.

When the user taps Post in the same run, publishing skips download/check/convert and goes
straight to Instagram. If the file isn't there (different run), publishing falls back to the
normal download path, so this is purely a speed-up.
"""
from __future__ import annotations

import logging
import os
import shutil

from . import video

log = logging.getLogger(__name__)
PREP_DIR = os.environ.get("PREPARED_DIR", ".prepared")


def prepared_path(file_id: str) -> str:
    return os.path.join(PREP_DIR, f"{file_id}.mp4")


def get_prepared(file_id: str) -> str | None:
    p = prepared_path(file_id)
    return p if os.path.exists(p) and os.path.getsize(p) > 0 else None


def discard(file_id: str) -> None:
    for p in (prepared_path(file_id), prepared_path(file_id) + ".src"):
        try:
            os.remove(p)
        except OSError:
            pass


def tools_available() -> bool:
    return bool(shutil.which("ffprobe"))


def prepare(src: str, file_id: str, rules: dict, probe=video.probe, transcode=video.transcode,
            auto_transcode: bool = True) -> tuple[str | None, str]:
    """Validate (and convert if needed) `src`. Returns (ready_path or None, human summary)."""
    os.makedirs(PREP_DIR, exist_ok=True)
    dst = prepared_path(file_id)
    try:
        info = probe(src)
    except Exception as exc:  # noqa: BLE001
        return None, f"could not read video: {exc}"
    errs = video.validate(info, rules)
    if not errs:
        shutil.move(src, dst)
        return dst, info.summary()
    if not (auto_transcode and transcode):
        return None, "; ".join(errs)
    tmp = dst + ".tmp.mp4"
    try:
        transcode(src, tmp)
        info2 = probe(tmp)
        errs2 = video.validate(info2, rules)
        if errs2:
            return None, "; ".join(errs2)
        os.replace(tmp, dst)
        return dst, info2.summary() + " (converted)"
    except Exception as exc:  # noqa: BLE001
        return None, f"conversion failed: {exc}"
    finally:
        for p in (tmp, src):
            try:
                os.remove(p)
            except OSError:
                pass
