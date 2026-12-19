from src.poll_job import process_updates
from src.state import POSTED
from src.video import VideoInfo
from tests.test_handlers import GOOD, cb, env  # noqa: F401


def test_vp9_is_transcoded_then_published(env):  # noqa: F811
    vp9 = VideoInfo(size=1000, duration=10, width=1080, height=1920, codec="vp9",
                    format_name="mov,mp4", audio_codec="aac")
    calls = []

    def probe(path):
        return GOOD if path.endswith("reel_fixed.mp4") else vp9

    ctx, tg, drive, ig = env([cb(1, "post:page1:f1")], probe=probe)
    ctx.transcode = lambda s, d: calls.append((s, d))
    process_updates(ctx)
    assert calls and ctx.state.get("f1")["status"] == POSTED and len(ig.published) == 1
