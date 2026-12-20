"""Instagram Graph API (Instagram Login) – Reels resumable publishing."""
from __future__ import annotations

import logging
import os
import time
from typing import Callable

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
        self.s = session or requests.Session()

    def _req(self, method: str, path: str, **params) -> dict:
        params["access_token"] = self.token
        url = f"{self.host}/{self.version}/{path}"
        try:
            if method == "GET":
                r = self.s.get(url, params=params, timeout=60)
            else:
                r = self.s.post(url, data=params, timeout=60)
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

    def create_resumable_container(self, caption: str) -> tuple[str, str | None]:
        d = self._req("POST", f"{self.ig_id}/media", media_type="REELS",
                      upload_type="resumable", caption=caption, share_to_feed="true")
        return d["id"], d.get("uri")

    def upload(self, container_id: str, path: str, uri: str | None = None) -> None:
        url = uri or f"{RUPLOAD}/{self.version}/{container_id}"
        size = os.path.getsize(path)
        headers = {"Authorization": f"OAuth {self.token}", "offset": "0", "file_size": str(size)}
        with open(path, "rb") as f:
            try:
                r = self.s.post(url, headers=headers, data=f, timeout=1800)
                data = r.json()
            except (requests.RequestException, ValueError) as exc:
                raise IGError(f"upload failed: {exc}") from exc
        if r.status_code >= 400 or not data.get("success", False):
            raise IGError(f"upload failed: HTTP {r.status_code}: {str(data)[:300]}")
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

    def business_discovery(self, username: str, limit: int = 45) -> dict:
        f = (f"business_discovery.username({username}){{username,followers_count,"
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
