"""Auto-generate Instagram Reel captions + hashtags from a video using Gemini (free tier).

Uses only `requests` (no extra SDK dependency). Only runs when GEMINI_API_KEY is set
and the Drive video has no matching .txt caption file.
"""
from __future__ import annotations

import base64
import logging
import os
import time

import requests

log = logging.getLogger(__name__)
API = "https://generativelanguage.googleapis.com"
DEFAULT_MODEL = "gemini-2.5-flash"
INLINE_LIMIT_BYTES = 18 * 1024 * 1024  # Gemini inlineData cap is ~20 MB


class CaptionError(Exception):
    pass


PROMPT = (
    "Watch this Instagram Reel carefully. Write an engaging, concise Instagram caption "
    "(1-2 punchy lines, max 1-2 emojis) that fits what happens in the video, followed by "
    "a blank line and 8-12 relevant, high-reach hashtags on one line. "
    "Output ONLY the final caption and hashtags — no quotes, no labels, no extra commentary."
)


def _upload_file(path: str, api_key: str, session: requests.Session, mime: str = "video/mp4") -> str:
    size = os.path.getsize(path)
    r = session.post(
        f"{API}/upload/v1beta/files",
        params={"key": api_key},
        headers={
            "X-Goog-Upload-Protocol": "resumable",
            "X-Goog-Upload-Command": "start",
            "X-Goog-Upload-Header-Content-Length": str(size),
            "X-Goog-Upload-Header-Content-Type": mime,
            "Content-Type": "application/json",
        },
        json={"file": {"display_name": os.path.basename(path)}},
        timeout=60,
    )
    if r.status_code >= 400 or "x-goog-upload-url" not in {k.lower() for k in r.headers}:
        raise CaptionError(f"Gemini upload start failed: HTTP {r.status_code}: {r.text[:300]}")
    upload_url = next(v for k, v in r.headers.items() if k.lower() == "x-goog-upload-url")
    with open(path, "rb") as f:
        r2 = session.post(
            upload_url,
            headers={
                "Content-Length": str(size),
                "X-Goog-Upload-Offset": "0",
                "X-Goog-Upload-Command": "upload, finalize",
            },
            data=f,
            timeout=300,
        )
    if r2.status_code >= 400:
        raise CaptionError(f"Gemini upload failed: HTTP {r2.status_code}: {r2.text[:300]}")
    info = r2.json().get("file", {})
    name, uri = info.get("name"), info.get("uri")
    if not name or not uri:
        raise CaptionError(f"Gemini upload returned unexpected response: {info}")
    deadline = time.monotonic() + 180
    while info.get("state") == "PROCESSING":
        if time.monotonic() > deadline:
            raise CaptionError("Gemini video processing timed out")
        time.sleep(3)
        st = session.get(f"{API}/v1beta/{name}", params={"key": api_key}, timeout=30)
        info = st.json()
    if info.get("state") == "FAILED":
        raise CaptionError(f"Gemini failed to process video: {info}")
    return uri


def generate_caption(
    path: str,
    api_key: str,
    *,
    model: str = DEFAULT_MODEL,
    page_name: str = "",
    trending_hashtags: list[str] | None = None,
    max_chars: int = 2200,
    max_hashtags: int = 30,
    session: requests.Session | None = None,
) -> str:
    if not api_key:
        raise CaptionError("GEMINI_API_KEY is not set")
    s = session or requests.Session()
    prompt = PROMPT if not page_name else f"{PROMPT}\nAccount name: {page_name}"
    if trending_hashtags:
        prompt += ("\nHashtags currently trending in this niche (prefer the relevant ones): "
                   + " ".join("#" + t for t in trending_hashtags[:20]))
    if os.path.getsize(path) <= INLINE_LIMIT_BYTES:
        with open(path, "rb") as f:
            b64 = base64.b64encode(f.read()).decode("ascii")
        video_part = {"inline_data": {"mime_type": "video/mp4", "data": b64}}
    else:
        uri = _upload_file(path, api_key, s)
        video_part = {"file_data": {"mime_type": "video/mp4", "file_uri": uri}}

    r = s.post(
        f"{API}/v1beta/models/{model}:generateContent",
        params={"key": api_key},
        json={"contents": [{"parts": [video_part, {"text": prompt}]}]},
        timeout=120,
    )
    if r.status_code >= 400:
        raise CaptionError(f"Gemini generateContent failed: HTTP {r.status_code}: {r.text[:300]}")
    data = r.json()
    try:
        text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
    except (KeyError, IndexError, TypeError) as exc:
        raise CaptionError(f"Unexpected Gemini response: {str(data)[:300]}") from exc
    return trim_caption(text, max_chars=max_chars, max_hashtags=max_hashtags)


def trim_caption(text: str, *, max_chars: int = 2200, max_hashtags: int = 30) -> str:
    """Enforce Instagram's caption length and hashtag limits."""
    seen_tags = 0
    out_lines = []
    for line in text.strip().splitlines():
        words = []
        for w in line.split():
            if w.startswith("#"):
                if seen_tags >= max_hashtags:
                    continue
                seen_tags += 1
            words.append(w)
        out_lines.append(" ".join(words))
    cleaned = "\n".join(out_lines).strip()
    return cleaned[:max_chars].rstrip()
