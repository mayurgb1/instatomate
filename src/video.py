"""Validate a reel file against Instagram Reels specs using ffprobe."""
from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass


@dataclass
class VideoInfo:
    size: int
    duration: float
    width: int
    height: int
    codec: str
    format_name: str
    audio_codec: str | None = None

    def summary(self) -> str:
        return (f"{self.width}x{self.height} {self.codec}, {self.duration:.1f}s, "
                f"{self.size / 1_048_576:.1f} MB")


def probe(path: str) -> VideoInfo:
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path],
            capture_output=True, text=True, check=True, timeout=120).stdout
    except FileNotFoundError as exc:
        raise RuntimeError("ffprobe not found – install ffmpeg") from exc
    except subprocess.CalledProcessError as exc:
        raise ValueError(f"ffprobe could not read the file: {exc.stderr.strip()[:300]}") from exc
    data = json.loads(out)
    streams = data.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if v is None:
        raise ValueError("no video stream found")
    w, h = int(v.get("width", 0)), int(v.get("height", 0))
    rotation = int(float(v.get("tags", {}).get("rotate", 0) or 0))
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rotation = int(float(sd["rotation"]))
    if abs(rotation) % 180 == 90:
        w, h = h, w
    fmt = data.get("format", {})
    return VideoInfo(
        size=os.path.getsize(path),
        duration=float(fmt.get("duration") or v.get("duration") or 0),
        width=w, height=h, codec=v.get("codec_name", ""),
        format_name=fmt.get("format_name", ""),
        audio_codec=a.get("codec_name") if a else None,
    )


def validate(info: VideoInfo, rules: dict) -> list[str]:
    errs = []
    max_mb = rules.get("max_size_mb", 300)
    if info.size > max_mb * 1_048_576:
        errs.append(f"file is {info.size / 1_048_576:.1f} MB (max {max_mb} MB)")
    lo, hi = rules.get("min_duration_s", 3), rules.get("max_duration_s", 900)
    if not lo <= info.duration <= hi:
        errs.append(f"duration {info.duration:.1f}s outside {lo}-{hi}s")
    codecs = rules.get("allowed_codecs", ["h264", "hevc"])
    if info.codec not in codecs:
        errs.append(f"video codec '{info.codec}' not allowed (use {', '.join(codecs)})")
    fmts = rules.get("allowed_formats", ["mp4", "mov"])
    if not any(f in info.format_name.split(",") for f in fmts):
        errs.append(f"container '{info.format_name}' is not MP4/MOV")
    if info.width <= 0 or info.height <= 0:
        errs.append("could not determine resolution")
    else:
        ratio, target = info.width / info.height, rules.get("aspect_ratio", 9 / 16)
        if abs(ratio - target) > rules.get("aspect_tolerance", 0.03):
            errs.append(f"aspect ratio {info.width}x{info.height} ({ratio:.3f}) is not 9:16")
        if info.width > rules.get("max_width", 1920):
            errs.append(f"width {info.width}px exceeds {rules.get('max_width', 1920)}px")
    if info.audio_codec and info.audio_codec != "aac":
        errs.append(f"audio codec '{info.audio_codec}' should be AAC")
    return errs


def transcode(src: str, dst: str) -> None:
    """Fast re-encode to Instagram-safe H.264/AAC 9:16 MP4 (never upscales 720p to 1080p)."""
    vf = ("scale='min(1080,iw)':'min(1920,ih)':force_original_aspect_ratio=decrease,"
          "pad='max(iw,ih*9/16)':'max(ih,iw*16/9)':(ow-iw)/2:(oh-ih)/2:color=black,"
          "scale='trunc(iw/2)*2':'trunc(ih/2)*2',setsar=1,fps=30")
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", src, "-vf", vf,
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "24", "-maxrate", "2500k", "-bufsize", "5000k",
           "-profile:v", "high", "-level", "4.0",
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2",
           "-movflags", "+faststart", dst]
    try:
        subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=1800)
    except FileNotFoundError as exc:
        raise RuntimeError("ffmpeg not found – install ffmpeg") from exc
    except subprocess.CalledProcessError as exc:
        raise ValueError(f"ffmpeg transcode failed: {exc.stderr.strip()[:300]}") from exc


def validate_caption(caption: str, rules: dict) -> list[str]:
    errs = []
    if len(caption) > rules.get("max_caption_chars", 2200):
        errs.append(f"caption has {len(caption)} chars (max {rules.get('max_caption_chars', 2200)})")
    tags = sum(1 for w in caption.split() if w.startswith("#"))
    if tags > rules.get("max_hashtags", 30):
        errs.append(f"caption has {tags} hashtags (max {rules.get('max_hashtags', 30)})")
    return errs


def make_story_teaser(src: str, dst: str, max_seconds: float = 12.0) -> None:
    """Cut a 12-second cliffhanger Story teaser with a clean 'NEW REEL ON PROFILE' CTA pill."""
    import tempfile
    from pathlib import Path

    overlay_png = ""
    try:
        from PIL import Image, ImageDraw, ImageFont
        ov = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)
        font_path = Path(__file__).resolve().parents[1] / "tools" / "puppet_reel" / "BebasNeue.ttf"
        label = "NEW REEL LIVE — POORI KAHANI PROFILE MEIN!"
        sz = 56
        f_big = ImageFont.truetype(str(font_path), sz) if font_path.exists() else ImageFont.load_default()
        if font_path.exists():
            while f_big.getlength(label) > 840 and sz > 38:
                sz -= 2
                f_big = ImageFont.truetype(str(font_path), sz)
        # Clean pill near top safe zone (y=128..226) so it never clashes with top_strip (y=412) or karaoke (y=1440)
        bx0, by0, bx1, by1 = 84, 128, 996, 226
        d.rounded_rectangle([bx0 + 4, by0 + 6, bx1 + 4, by1 + 6], radius=24, fill=(0, 0, 0, 130))
        d.rounded_rectangle([bx0, by0, bx1, by1], radius=24, fill=(246, 198, 60, 248), outline=(27, 38, 70, 255), width=5)
        d.text(((bx0 + bx1) / 2, (by0 + by1) / 2 + 2), label, font=f_big, fill=(27, 38, 70, 255), anchor="mm")
        fd, overlay_png = tempfile.mkstemp(prefix="story_ov_", suffix=".png")
        os.close(fd)
        ov.save(overlay_png)
    except Exception:  # noqa: BLE001
        overlay_png = ""

    try:
        if overlay_png and os.path.exists(overlay_png):
            cmd = [
                "ffmpeg", "-y", "-v", "error", "-t", f"{max_seconds:.1f}", "-i", src, "-i", overlay_png,
                "-filter_complex", "[0:v]scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30[base];[base][1:v]overlay=0:0",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-profile:v", "high", "-level", "4.0",
                "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2",
                "-movflags", "+faststart", dst,
            ]
        else:
            cmd = [
                "ffmpeg", "-y", "-v", "error", "-t", f"{max_seconds:.1f}", "-i", src,
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-profile:v", "high", "-level", "4.0",
                "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2",
                "-movflags", "+faststart", dst,
            ]
        subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=300)
    finally:
        if overlay_png and os.path.exists(overlay_png):
            try:
                os.remove(overlay_png)
            except OSError:
                pass
