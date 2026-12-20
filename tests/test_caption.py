from src.caption import build_prompt, trim_caption
from src.state import State


def test_trim_caption_strips_spam_and_limits_hashtags_and_chars():
    tags = "#f4f #l4l #follow #stickman #horrorstory #interactivestory #youdecide #pov #animation #reels #viralreels #storytime #3danimation #extra1 #extra2"
    out = trim_caption(f"Cool reel!\n\n{tags}", max_chars=2200, max_hashtags=10)
    assert out.startswith("Cool reel!")
    found = [w for w in out.split() if w.startswith("#")]
    assert len(found) == 10
    assert "#f4f" not in out and "#l4l" not in out and "#follow" not in out
    assert "#reels" in out and "#viralreels" in out

    short = trim_caption("x" * 100, max_chars=25, max_hashtags=12)
    assert len(short) == 25


def test_trim_caption_deduplicates_hashtags():
    out = trim_caption("Hook\n\n#Stickman #stickman #Horror", max_hashtags=12)
    assert [w for w in out.split() if w.startswith("#")] == ["#Stickman", "#Horror"]


def test_build_prompt_includes_trends_angle_and_credit():
    p = build_prompt(
        page_name="StickMan Dimension",
        angle="dm_share",
        trending_hashtags=["stickmananimation", "f4f", "whatwouldyoudo"],
        top_hooks=["Part 2: you're the last person on Earth"],
        seo_keywords=["stickman horror story", "choose your own ending"],
        credit_handle="@creator1",
    )
    assert "DM SHARE TRIGGER" in p
    assert "last person on Earth" in p
    assert "stickman horror story" in p
    assert "#stickmananimation" in p and "#f4f" not in p.split("Verified high-velocity")[1]
    assert "🎥 Credit: @creator1" in p


def test_state_stores_generated_caption():
    s = State()
    s.add_awaiting("page1", "f1", "a.mp4", None, 10, caption="Watch this #stickman")
    assert s.get("f1")["caption"] == "Watch this #stickman"
