from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest

from src.instagram import IGError, InstagramClient, stage_github_asset
from src.poll_job import process_updates
from src.state import POSTED
from tests.test_handlers import FakeIG, cb, env  # noqa: F401


class FakeResp:
    def __init__(self, status_code=200, data=None, text=""):
        self.status_code = status_code
        self._data = data if data is not None else {}
        self.text = text or str(self._data)

    def json(self):
        return self._data


class FakeSession:
    def __init__(self, handlers):
        self.handlers = handlers
        self.calls = []

    def get(self, url, **kw):
        self.calls.append(("GET", url, kw))
        return self.handlers("GET", url, kw)

    def post(self, url, **kw):
        self.calls.append(("POST", url, kw))
        return self.handlers("POST", url, kw)

    def delete(self, url, **kw):
        self.calls.append(("DELETE", url, kw))
        return self.handlers("DELETE", url, kw)


def test_stage_github_asset_creates_release_uploads_and_deletes(tmp_path):
    p = tmp_path / "clip.mp4"
    p.write_bytes(b"fake-mp4-bytes")
    old_ts = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()
    created_rel = []

    def handle(method, url, kw):
        if method == "GET" and url.endswith("/releases/tags/upload-staging"):
            return FakeResp(404)
        if method == "POST" and url.endswith("/releases"):
            created_rel.append(kw["json"])
            return FakeResp(201, {
                "id": 99,
                "upload_url": "https://uploads.github.com/repos/u/r/releases/99/assets{?name,label}",
                "assets": [{"id": 55, "created_at": old_ts}],
            })
        if method == "POST" and "uploads.github.com" in url:
            assert kw["headers"]["Content-Type"] == "video/mp4"
            return FakeResp(201, {
                "id": 777,
                "browser_download_url": "https://github.com/u/r/releases/download/upload-staging/reel.mp4",
            })
        if method == "DELETE":
            return FakeResp(204)
        raise AssertionError(f"unexpected {method} {url}")

    sess = FakeSession(handle)
    with stage_github_asset(str(p), "u/r", "tok", session=sess) as url:
        assert url == "https://github.com/u/r/releases/download/upload-staging/reel.mp4"

    assert created_rel and created_rel[0]["prerelease"] is True
    deletes = [u for m, u, _ in sess.calls if m == "DELETE"]
    assert any(u.endswith("/assets/55") for u in deletes)   # stale cleanup
    assert any(u.endswith("/assets/777") for u in deletes)  # current asset cleaned up


def test_stage_github_asset_deletes_even_on_exception(tmp_path):
    p = tmp_path / "clip.mp4"
    p.write_bytes(b"abc")

    def handle(method, url, kw):
        if method == "GET":
            return FakeResp(200, {
                "id": 1,
                "upload_url": "https://uploads.github.com/repos/u/r/releases/1/assets{?name}",
                "assets": [],
            })
        if method == "POST":
            return FakeResp(201, {"id": 888, "browser_download_url": "https://example.com/a.mp4"})
        if method == "DELETE":
            return FakeResp(204)
        raise AssertionError(url)

    sess = FakeSession(handle)
    with pytest.raises(RuntimeError, match="boom"):
        with stage_github_asset(str(p), "u/r", "tok", session=sess):
            raise RuntimeError("boom")

    assert any(m == "DELETE" and u.endswith("/assets/888") for m, u, _ in sess.calls)


def test_upload_recovers_when_proxy_times_out_but_container_finished(tmp_path):
    p = tmp_path / "clip.mp4"
    p.write_bytes(b"0123456789")

    def handle(method, url, kw):
        if method == "POST" and "rupload.facebook.com" in url:
            assert kw["headers"]["Content-Type"] == "application/octet-stream"
            return FakeResp(400, {"debug_info": {"retriable": False, "type": "ProcessingFailedError"}})
        if method == "GET":
            return FakeResp(200, {"status_code": "FINISHED"})
        raise AssertionError(url)

    ig = InstagramClient("ig1", "tok", session=FakeSession(handle))
    ig.upload("c1", str(p), "https://rupload.facebook.com/ig-api-upload/v21.0/c1")


def test_upload_raises_when_processing_failed_and_not_finished(tmp_path):
    p = tmp_path / "clip.mp4"
    p.write_bytes(b"0123456789")

    def handle(method, url, kw):
        if method == "POST":
            return FakeResp(400, {"debug_info": {"retriable": False, "type": "ProcessingFailedError"}})
        if method == "GET":
            return FakeResp(200, {"status_code": "IN_PROGRESS"})
        raise AssertionError(url)

    ig = InstagramClient("ig1", "tok", session=FakeSession(handle))
    with pytest.raises(IGError, match="ProcessingFailedError"):
        ig.upload("c1", str(p), "https://rupload.facebook.com/ig-api-upload/v21.0/c1")


def test_publish_prefers_async_video_url_when_stager_available(env):  # noqa: F811
    class UrlIG(FakeIG):
        def __init__(self):
            super().__init__()
            self.url_calls = []
            self.rupload_calls = 0

        def create_url_container(self, video_url, caption):
            self.url_calls.append((video_url, caption))
            cid = "c_url_1"
            self.containers[cid] = "FINISHED"
            return cid

        def upload(self, cid, path, uri=None):
            self.rupload_calls += 1
            super().upload(cid, path, uri)

    cleaned = []

    @contextmanager
    def fake_stager(path):
        try:
            yield "https://cdn.example.com/staged.mp4"
        finally:
            cleaned.append(path)

    ig = UrlIG()
    ctx, tg, drive, _ = env([cb(1, "post:page1:f1")], ig=ig)
    ctx.stage_video = fake_stager
    process_updates(ctx)

    assert ctx.state.get("f1")["status"] == POSTED
    assert ig.url_calls == [("https://cdn.example.com/staged.mp4", "Hello #reel")]
    assert ig.rupload_calls == 0
    assert len(cleaned) == 1


def test_publish_falls_back_to_rupload_if_staging_fails(env):  # noqa: F811
    class UrlIG(FakeIG):
        def create_url_container(self, video_url, caption):
            raise AssertionError("should not be called when staging fails")

    @contextmanager
    def broken_stager(path):
        raise RuntimeError("github staging unavailable")
        yield  # pragma: no cover

    ig = UrlIG()
    ctx, tg, drive, _ = env([cb(1, "post:page1:f1")], ig=ig)
    ctx.stage_video = broken_stager
    process_updates(ctx)

    assert ctx.state.get("f1")["status"] == POSTED
    assert len(ig.published) == 1
