"""Instagram Graph API (Instagram Login) – Reels resumable publishing."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import logging
import os
import threading
import time
import uuid
from typing import Callable, Iterator

import requests

from .retry import PermanentError

log = logging.getLogger(__name__)
GRAPH = "https://graph.facebook.com"
RUPLOAD = "https://rupload.facebook.com/ig-api-upload"
# OAuth / permission errors: retrying will not help
PERMANENT_CODES = {10, 100, 190, 200, 803}


class IGError(Exception):
    pass


class IGPermanentError(IGError, PermanentError):
    pass


class ContainerError(IGError):
    """Container processing ended in ERROR/EXPIRED – a new container is needed."""


class InstagramClient:
    def __init__(self, ig_id: str, token: str, version: str = "v21.0",
                 host: str = GRAPH, session: requests.Session | None = None):
        self.ig_id, self.token, self.version = ig_id, token, version
        self.host = host.rstrip("/")
        self._injected_session = session
        self._local = threading.local()
        self.s = session or requests.Session()

    def _session(self) -> requests.Session:
        if self._injected_session is not None:
            return self._injected_session
        s = getattr(self._local, "session", None)
        if s is None:
            s = requests.Session()
            self._local.session = s
        return s

    def _req(self, method: str, path: str, **params) -> dict:
        params["access_token"] = self.token
        url = f"{self.host}/{self.version}/{path}"
        try:
            sess = self._session()
            if method == "GET":
                r = sess.get(url, params=params, timeout=60)
            else:
                r = sess.post(url, data=params, timeout=60)
            data = r.json()
        except (requests.RequestException, ValueError) as exc:
            raise IGError(f"{method} {path}: network/parse error: {exc}") from exc
        if r.status_code >= 400 or "error" in data:
            err = data.get("error", {})
            msg = (f"{method} {path}: HTTP {r.status_code} code={err.get('code')} "
                   f"subcode={err.get('error_subcode')}: {err.get('message', r.text[:300])}")
            if err.get("code") in PERMANENT_CODES and r.status_code < 500:
                raise IGPermanentError(msg)
            raise IGError(msg)
        return data

    def publishing_limit(self) -> tuple[int, int]:
        d = self._req("GET", f"{self.ig_id}/content_publishing_limit",
                      fields="quota_usage,config")["data"][0]
        return int(d.get("quota_usage", 0)), int(d.get("config", {}).get("quota_total", 50))

    def create_url_container(self, video_url: str, caption: str) -> str:
        """Create an async Reels container from a public video URL (avoids rupload's ~34s proxy timeout)."""
        d = self._req("POST", f"{self.ig_id}/media", media_type="REELS",
                      video_url=video_url, caption=caption, share_to_feed="true")
        return d["id"]

    def create_story_url_container(self, video_url: str) -> str:
        """Create an async Video Story container from a public video URL."""
        d = self._req("POST", f"{self.ig_id}/media", media_type="STORIES", video_url=video_url)
        return d["id"]

    def create_resumable_story_container(self) -> tuple[str, str | None]:
        d = self._req("POST", f"{self.ig_id}/media", media_type="STORIES", upload_type="resumable")
        return d["id"], d.get("uri")

    def post_comment(self, media_id: str, message: str) -> str:
        """Post the first engagement comment on a newly published Reel."""
        d = self._req("POST", f"{media_id}/comments", message=message)
        return str(d.get("id", ""))

    def create_resumable_container(self, caption: str) -> tuple[str, str | None]:
        d = self._req("POST", f"{self.ig_id}/media", media_type="REELS",
                      upload_type="resumable", caption=caption, share_to_feed="true")
        return d["id"], d.get("uri")

    def upload(self, container_id: str, path: str, uri: str | None = None) -> None:
        url = uri or f"{RUPLOAD}/{self.version}/{container_id}"
        size = os.path.getsize(path)
        headers = {
            "Authorization": f"OAuth {self.token}",
            "offset": "0",
            "file_size": str(size),
            "Content-Type": "application/octet-stream",
        }
        with open(path, "rb") as f:
            try:
                r = self.s.post(url, headers=headers, data=f, timeout=1800)
                data = r.json()
            except (requests.RequestException, ValueError) as exc:
                raise IGError(f"upload failed: {exc}") from exc
        if r.status_code >= 400 or not data.get("success", False):
            body_str = str(data)[:300]
            # Meta's rupload proxy times out after ~34s with ProcessingFailedError even when
            # the backend accepted the file and finishes processing asynchronously.
            if "ProcessingFailedError" in body_str or r.status_code >= 500:
                try:
                    st = self.container_status(container_id)
                    if st.startswith(("FINISHED", "PUBLISHED")):
                        log.warning("rupload returned HTTP %d (%s), but container %s is %s – continuing",
                                    r.status_code, body_str, container_id, st)
                        return
                except Exception:  # noqa: BLE001
                    pass
            raise IGError(f"upload failed: HTTP {r.status_code}: {body_str}")
        log.info("Uploaded %d bytes to container %s", size, container_id)

    def container_status(self, container_id: str) -> str:
        d = self._req("GET", container_id, fields="status_code,status")
        return d.get("status_code", "UNKNOWN") + (f" ({d['status']})" if d.get("status") and
                                                   d.get("status_code") == "ERROR" else "")

    def wait_until_finished(self, container_id: str, interval: float = 10, timeout: float = 900,
                            sleep: Callable[[float], None] = time.sleep,
                            clock: Callable[[], float] = time.monotonic) -> None:
        deadline = clock() + timeout
        while True:
            st = self.container_status(container_id)
            log.info("Container %s status: %s", container_id, st)
            if st.startswith(("FINISHED", "PUBLISHED")):
                return
            if st.startswith(("ERROR", "EXPIRED")):
                raise ContainerError(f"container {container_id} status {st}")
            if clock() > deadline:
                raise IGError(f"container {container_id} not ready after {timeout}s (last: {st})")
            sleep(interval)

    def publish(self, container_id: str) -> str:
        return self._req("POST", f"{self.ig_id}/media_publish", creation_id=container_id)["id"]

    def permalink(self, media_id: str) -> str:
        return self._req("GET", media_id, fields="permalink").get("permalink", "")

    def recent_media(self, limit: int = 6) -> list[dict]:
        """Fetch the page's most recent published media (used to avoid blind retries after uncertain publish)."""
        d = self._req("GET", f"{self.ig_id}/media",
                      fields="id,caption,permalink,timestamp,media_type", limit=limit)
        return d.get("data") or []

    def profile_stats(self) -> dict:
        """Fetch live profile counts (followers, follows, media_count) for the Growth Meter."""
        d = self._req("GET", self.ig_id, fields="id,username,followers_count,follows_count,media_count")
        return {
            "id": str(d.get("id", self.ig_id)),
            "username": str(d.get("username", "")),
            "followers_count": int(d.get("followers_count") or 0),
            "follows_count": int(d.get("follows_count") or 0),
            "media_count": int(d.get("media_count") or 0),
        }

    def own_reel_insights(self, limit: int = 10) -> list[dict]:
        """Fetch our own published Reels with Views, Reach, Saves, Shares, Replay ratio & Avg Watch Time."""
        d = self._req("GET", f"{self.ig_id}/media",
                      fields="id,caption,like_count,comments_count,permalink,timestamp,media_product_type,media_type",
                      limit=limit)
        out: list[dict] = []
        for m in d.get("data") or []:
            item = dict(m)
            ins = None
            try:
                ins = self._req(
                    "GET", f"{m['id']}/insights",
                    metric="views,reach,saved,shares,ig_reels_avg_watch_time,ig_reels_video_view_total_time",
                )
            except Exception:  # noqa: BLE001
                try:
                    ins = self._req("GET", f"{m['id']}/insights", metric="views,reach,saved,shares")
                except Exception:  # noqa: BLE001
                    ins = None
            if ins:
                for metric in ins.get("data") or []:
                    vals = metric.get("values") or [{}]
                    item[metric.get("name", "")] = int(vals[0].get("value") or 0)
            views = int(item.get("views") or 0)
            reach = int(item.get("reach") or 0)
            item["replay_x"] = round(views / reach, 2) if views and reach else 0.0
            avg_ms = int(item.get("ig_reels_avg_watch_time") or 0)
            tot_ms = int(item.get("ig_reels_video_view_total_time") or 0)
            item["avg_watch_time_s"] = round(avg_ms / 1000.0, 2) if avg_ms > 0 else 0.0
            item["total_watch_time_s"] = round(tot_ms / 1000.0, 1) if tot_ms > 0 else 0.0
            out.append(item)
        return out

    # ---------- Trend Radar (read-only, official endpoints) ----------
    MEDIA_FIELDS = ("id,caption,media_type,media_product_type,like_count,comments_count,"
                    "permalink,timestamp")

    def hashtag_id(self, name: str) -> str | None:
        d = self._req("GET", "ig_hashtag_search", user_id=self.ig_id, q=name.lstrip("#"))
        data = d.get("data") or []
        return data[0]["id"] if data else None

    def hashtag_media(self, hashtag_id: str, edge: str = "top_media", limit: int = 50) -> list[dict]:
        d = self._req("GET", f"{hashtag_id}/{edge}", user_id=self.ig_id,
                      fields=self.MEDIA_FIELDS, limit=limit)
        return d.get("data") or []

    def business_discovery(self, username: str, limit: int = 18) -> dict:
        f = (f"business_discovery.username({username}){{username,name,biography,followers_count,"
             f"media.limit({limit}){{{self.MEDIA_FIELDS}}}}}")
        return self._req("GET", self.ig_id, fields=f).get("business_discovery", {})


def refresh_long_lived_token(token: str, session: requests.Session | None = None) -> tuple[str, int]:
    s = session or requests.Session()
    r = s.get(f"{GRAPH}/refresh_access_token",
              params={"grant_type": "ig_refresh_token", "access_token": token}, timeout=60)
    data = r.json()
    if r.status_code >= 400 or "access_token" not in data:
        raise IGError(f"token refresh failed: HTTP {r.status_code}: {data.get('error', data)}")
    return data["access_token"], int(data.get("expires_in", 0))


@contextmanager
def stage_github_asset(path: str, repo: str, token: str, tag: str = "upload-staging",
                       session: requests.Session | None = None) -> Iterator[str]:
    """Upload a video temporarily as a GitHub prerelease asset for async IG `video_url` ingestion,
    then delete the asset on exit. Free, fast CDN, zero 34s rupload timeout."""
    s = session or requests.Session()
    api_headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    base = f"https://api.github.com/repos/{repo}"

    # 1. Reuse one persistent prerelease so we never spam git tags or trigger CI runs
    r = s.get(f"{base}/releases/tags/{tag}", headers=api_headers, timeout=30)
    if r.status_code == 404:
        r = s.post(
            f"{base}/releases", headers=api_headers,
            json={"tag_name": tag, "name": "Temporary Upload Staging",
                  "body": "Ephemeral staging area for Instagram async video_url ingestion (auto-cleaned).",
                  "prerelease": True, "draft": False},
            timeout=30,
        )
    if r.status_code >= 400:
        raise RuntimeError(f"GitHub staging release failed (HTTP {r.status_code}): {r.text[:200]}")
    rel = r.json()

    # Best-effort cleanup of any stale assets (>2h old) left behind by crashed/cancelled runs
    cutoff = datetime.now(timezone.utc) - timedelta(hours=2)
    for old in rel.get("assets") or []:
        try:
            created = datetime.fromisoformat(old["created_at"].replace("Z", "+00:00"))
            if created < cutoff:
                s.delete(f"{base}/releases/assets/{old['id']}", headers=api_headers, timeout=20)
        except Exception:  # noqa: BLE001
            pass

    upload_base = rel["upload_url"].split("{", 1)[0]
    asset_name = f"reel_{uuid.uuid4().hex[:12]}.mp4"
    size = os.path.getsize(path)
    up_headers = {**api_headers, "Content-Type": "video/mp4", "Content-Length": str(size)}
    with open(path, "rb") as fh:
        ur = s.post(f"{upload_base}?name={asset_name}", headers=up_headers, data=fh, timeout=300)
    if ur.status_code >= 400:
        raise RuntimeError(f"GitHub asset upload failed (HTTP {ur.status_code}): {ur.text[:200]}")
    asset = ur.json()
    asset_id = asset["id"]
    download_url = asset["browser_download_url"]
    log.info("Staged %.2f MB video at temporary release asset %s", size / 1_048_576, asset_name)
    try:
        yield download_url
    finally:
        try:
            dr = s.delete(f"{base}/releases/assets/{asset_id}", headers=api_headers, timeout=30)
            if dr.status_code < 400:
                log.info("Deleted temporary staging asset %s", asset_name)
            else:
                log.warning("Could not delete staging asset %s (HTTP %d)", asset_name, dr.status_code)
        except Exception as exc:  # noqa: BLE001
            log.warning("Could not delete staging asset %s: %s", asset_name, exc)
