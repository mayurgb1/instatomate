from src.poll_job import process_updates
from src.state import AWAITING
from tests.test_handlers import USER, env  # noqa: F401  (fixture re-export)


def msg(uid, text, user=USER):
    return {"update_id": uid, "message": {"from": {"id": user}, "text": text}}


def test_pending_command(env):  # noqa: F811
    ctx, tg, drive, ig = env([msg(1, "/pending")])
    process_updates(ctx)
    assert "1 pending" in tg.sent[-1][0] and "a.mp4" in tg.sent[-1][0]


def test_queue_command_queues_next_file(env):  # noqa: F811
    ctx, tg, drive, ig = env([msg(1, "/queue@MyBot")])
    process_updates(ctx)
    assert ctx.state.get("f2")["status"] == AWAITING
    assert tg.sent[-1][1][0][0]["callback_data"] == "post:page1:f2"


def test_commands_from_strangers_ignored(env):  # noqa: F811
    ctx, tg, drive, ig = env([msg(1, "/queue", user=5)])
    process_updates(ctx)
    assert ctx.state.get("f2") is None and tg.sent == []
