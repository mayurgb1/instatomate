from src.caption import trim_caption
from src.state import State


def test_trim_caption_limits_hashtags_and_chars():
    tags = " ".join(f"#t{i}" for i in range(40))
    out = trim_caption(f"Cool reel!\n\n{tags}", max_chars=2200, max_hashtags=30)
    assert out.startswith("Cool reel!")
    assert sum(1 for w in out.split() if w.startswith("#")) == 30
    assert "#t29" in out and "#t30" not in out

    short = trim_caption("x" * 100, max_chars=25, max_hashtags=30)
    assert len(short) == 25


def test_state_stores_generated_caption():
    s = State()
    s.add_awaiting("page1", "f1", "a.mp4", None, 10, caption="Watch this #stickman")
    assert s.get("f1")["caption"] == "Watch this #stickman"
