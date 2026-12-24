"""Algorithm-engineered Instagram Reels caption & hashtag writer (Gemini free tier).

Grounded in 2025/2026 Instagram Reels ranking signals (Watch Time / Replays,
DM Sends per Reach, Saves, Comment Debates, and Semantic Search SEO):
  - Line 1 (<=110 chars, before "...more"): scroll-stopping hook tailored to the video
  - Line 2: short natural keyword-rich Reels SEO sentence (boosts search & replay dwell)
  - Line 3: ONE high-intent engagement trigger (DM share OR debate/A-vs-B comment)
  - Final line: 4-5 laser-focused niche hashtags (zero spam tags like #fyp/#viral/#reels)

Automatically absorbs live winning hooks, SEO keywords, and clean trending hashtags
from trends.json. Supports 4 selectable angles for one-tap Telegram rewrites.
"""
from __future__ import annotations

import base64
import logging
import os
import time

import requests

log = logging.getLogger(__name__)
API = "https://generativelanguage.googleapis.com"
DEFAULT_MODEL = "gemini-3-flash-preview"
FALLBACK_MODELS = ["gemini-3-flash-preview", "gemini-3.5-flash-lite"]
INLINE_LIMIT_BYTES = 18 * 1024 * 1024  # Gemini inlineData cap is ~20 MB

SPAM_TAGS = {
    "follow", "followme", "followforfollow", "f4f", "like", "likeforlike", "l4l",
    "share", "comment", "claudecode", "codedshorts", "video", "videos", "insta",
}

ANGLES: dict[str, str] = {
    "debate": (
        "Angle: COMMENT DEBATE. Focus the hook on the dilemma/choice in the video and end with "
        "a sharp A-vs-B or controversial question that makes viewers argue their choice in comments."
    ),
    "dm_share": (
        "Angle: DM SHARE TRIGGER. Make the hook painfully relatable or suspenseful and end with "
        "a specific friend-share CTA (e.g. 'Send this to the friend who would definitely...')."
    ),
    "curiosity": (
        "Angle: OPEN-LOOP CURIOSITY. Open with a mystery or twist teased in the video so viewers "
        "re-read and rewatch the loop to catch every detail."
    ),
    "pov": (
        "Angle: IMMERSIVE 2ND-PERSON POV. Write in tense present-tense 'You...' storytelling "
        "matching the exact time/setting shown in the video, ending with a one-line cliffhanger CTA."
    ),
}
ANGLE_ORDER = ["debate", "dm_share", "curiosity", "pov"]


class CaptionError(Exception):
    pass


BASE_PROMPT = """You are an elite Instagram Reels copywriter optimizing for the 2025/2026 Instagram algorithm.
Watch AND listen to this video carefully. Write a high-reach Instagram Reel caption following these exact rules:

1. LINE 1 (HOOK — max 105 characters, visible before "...more"):
   Stop the scroll with an instant curiosity gap, high-stakes tension, or bold question tied directly to what happens in the video. Max 1 emoji.
2. LINE 2 (VALUE + REELS SEO — 1 short punchy line):
   Add 1 concise, scannable line describing the scenario using natural searchable keywords (Instagram indexes captions as search queries and reading holds watch-time replays).
3. LINE 3 (ONE HIGH-INTENT CTA):
   Pick ONE strong engagement driver: either a comment debate / A-vs-B vote OR a specific DM-share trigger ("Send this to..."). Never ask for multiple actions.
4. FINAL LINE (12–15 HIGH-REACH TIERED HASHTAGS):
   Include 12 to 15 trending, high-reach hashtags on one line after a blank line:
   - 5 hyper-specific video/niche tags directly matching the video's subject and format
   - 5 mid-volume trending topic tags relevant to this audience and story type
   - 5 broad discovery tags (e.g. #reels #viralreels #explorepage #trendingreels)
   No duplicate hashtags and no follow/like spam (#f4f #l4l).

Output ONLY the final ready-to-post caption (no quotes, no labels like "Hook:", no explanations)."""


def build_prompt(
    *,
    page_name: str = "",
    angle: str = "auto",
    niche: str = "",
    language: str = "",
    cta_style: str = "",
    seed_hashtags: list[str] | None = None,
    trending_hashtags: list[str] | None = None,
    top_hooks: list[str] | None = None,
    seo_keywords: list[str] | None = None,
    credit_handle: str = "",
) -> str:
    parts = [BASE_PROMPT]
    if page_name:
        parts.append(f"Account name: {page_name}")
    if niche:
        parts.append(f"Channel niche: {niche}")
    if language:
        parts.append(f"Caption language: write Lines 1–3 in natural {language} matching the video's spoken tone (Roman script if Hinglish).")
    if cta_style:
        parts.append(f"Preferred CTA style: {cta_style}")
    if angle in ANGLES:
        parts.append(ANGLES[angle])
    if top_hooks:
        examples = "\n".join(f"- {h}" for h in top_hooks[:5])
        parts.append(f"Top-performing hooks in this niche THIS WEEK (match their punchy rhythm, never copy verbatim):\n{examples}")
    if seo_keywords:
        parts.append("High-intent Instagram Search keywords to weave naturally into Line 1–2 if relevant: "
                     + ", ".join(seo_keywords[:8]))
    merged_tags: list[str] = []
    for raw_t in list(trending_hashtags or []) + list(seed_hashtags or []):
        t = raw_t.lstrip("#").lower().strip()
        if t and t not in SPAM_TAGS and t not in merged_tags:
            merged_tags.append(t)
    clean = merged_tags[:25]
    if clean:
        parts.append("Verified high-velocity trending hashtags (use the 8–10 most relevant, plus 4–5 video-specific/discovery tags): "
                     + " ".join("#" + t for t in clean))
    if credit_handle:
        h = credit_handle.lstrip("@")
        parts.append(f"Keep this exact credit line just above the hashtags: 🎥 Credit: @{h}")
    return "\n\n".join(parts)


def _upload_file(path: str, api_key: str, session: requests.Session, mime: str = "video/mp4") -> str:
    size = os.path.getsize(path)
    r = session.post(
        f"{API}/upload/v1beta/files",
        headers={
            "x-goog-api-key": api_key,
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
        st = session.get(f"{API}/v1beta/{name}", headers={"x-goog-api-key": api_key}, timeout=30)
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
    angle: str = "auto",
    niche: str = "",
    language: str = "",
    cta_style: str = "",
    seed_hashtags: list[str] | None = None,
    trending_hashtags: list[str] | None = None,
    top_hooks: list[str] | None = None,
    seo_keywords: list[str] | None = None,
    credit_handle: str = "",
    max_chars: int = 2200,
    max_hashtags: int = 12,
    session: requests.Session | None = None,
) -> str:
    if not api_key:
        raise CaptionError("GEMINI_API_KEY is not set")
    s = session or requests.Session()
    prompt = build_prompt(
        page_name=page_name,
        angle=angle,
        niche=niche,
        language=language,
        cta_style=cta_style,
        seed_hashtags=seed_hashtags,
        trending_hashtags=trending_hashtags,
        top_hooks=top_hooks,
        seo_keywords=seo_keywords,
        credit_handle=credit_handle,
    )
    if os.path.getsize(path) <= INLINE_LIMIT_BYTES:
        with open(path, "rb") as f:
            b64 = base64.b64encode(f.read()).decode("ascii")
        video_part = {"inline_data": {"mime_type": "video/mp4", "data": b64}}
    else:
        uri = _upload_file(path, api_key, s)
        video_part = {"file_data": {"mime_type": "video/mp4", "file_uri": uri}}

    models_to_try = [model] + [m for m in FALLBACK_MODELS if m != model]
    data = None
    last_err = ""
    for m_name in models_to_try:
        gen_cfg: dict = {"maxOutputTokens": 4096}
        if "gemini-3-flash" in m_name or "gemini-4" in m_name:
            gen_cfg["thinkingConfig"] = {"thinkingBudget": 1024}
        r = s.post(
            f"{API}/v1beta/models/{m_name}:generateContent",
            headers={"x-goog-api-key": api_key},
            json={"contents": [{"parts": [video_part, {"text": prompt}]}], "generationConfig": gen_cfg},
            timeout=120,
        )
        if r.status_code < 400:
            data = r.json()
            break
        last_err = f"{m_name} HTTP {r.status_code}: {r.text[:240]}"
    if data is None:
        raise CaptionError(f"Gemini generateContent failed: {last_err}")
    try:
        parts = data["candidates"][0]["content"]["parts"]
        text = "\n".join(p["text"] for p in parts if "text" in p and not p.get("thought")).strip()
        if not text:
            text = parts[0]["text"].strip()
    except (KeyError, IndexError, TypeError) as exc:
        raise CaptionError(f"Unexpected Gemini response: {str(data)[:300]}") from exc
    return trim_caption(text, max_chars=max_chars, max_hashtags=max_hashtags)


def trim_caption(text: str, *, max_chars: int = 2200, max_hashtags: int = 12) -> str:
    """Enforce Instagram's 2025/2026 clean hashtag cap (strip spam tags + excess tags) and char limit."""
    seen_tags = 0
    seen_set: set[str] = set()
    out_lines = []
    for line in text.strip().splitlines():
        words = []
        for w in line.split():
            if w.startswith("#"):
                clean = w.lstrip("#").lower().rstrip(".,!?:;")
                if not clean or clean in SPAM_TAGS or clean in seen_set or seen_tags >= max_hashtags:
                    continue
                seen_set.add(clean)
                seen_tags += 1
            words.append(w)
        if words or not line.strip():
            out_lines.append(" ".join(words))
    cleaned = "\n".join(out_lines).strip()
    return cleaned[:max_chars].rstrip()
