from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from src.state import (AWAITING, DRY_RUN_OK, FAILED, POSTED, PUBLISHING, SKIPPED, State,
                       due_slots)

IST = ZoneInfo("Asia/Kolkata")


def test_add_awaiting_is_idempotent():
    s = State()
    assert s.add_awaiting("page1", "f1", "a.mp4", None, 10)
    assert not s.add_awaiting("page1", "f1", "a.mp4", None, 11)
    assert s.get("f1")["message_id"] == 10
    assert s.known_ids("page1") == {"f1"} and s.known_ids("page2") == set()


@pytest.mark.parametrize("status,ok", [(AWAITING, True), (FAILED, True), (PUBLISHING, True),
                                       (DRY_RUN_OK, True), (POSTED, False), (SKIPPED, False)])
def test_begin_publish_transitions(status, ok):
    s = State()
    s.add_awaiting("page1", "f1", "a.mp4", None, 1)
    s.mark("f1", status)
    assert s.begin_publish("f1") is ok
    assert s.get("f1")["status"] == (PUBLISHING if ok else status)


def test_begin_publish_unknown():
    assert State().begin_publish("nope") is False


def test_can_skip():
    s = State()
    s.add_awaiting("page1", "f1", "a.mp4", None, 1)
    assert s.can_skip("f1")
    s.mark("f1", POSTED)
    assert not s.can_skip("f1")
    assert not s.can_skip("missing")


def test_offset_never_goes_backwards():
    s = State()
    s.offset = 10
    s.offset = 5
    assert s.offset == 10


def test_save_load_roundtrip(tmp_path):
    p = tmp_path / "state.json"
    s = State()
    s.add_awaiting("page1", "f1", "ä.mp4", "t1", 1)
    s.offset = 42
    s.mark_slot("page1", "2026-12-19 09:00")
    s.save(str(p))
    s2 = State.load(str(p))
    assert s2.data == s.data
    assert State.load(str(tmp_path / "missing.json")).offset == 0


def test_due_slots():
    now = datetime(2026, 12, 19, 13, 20, tzinfo=IST)
    due, expired = due_slots(["09:00", "13:00", "18:00"], now, [], 90)
    assert due == ["2026-12-19 13:00"]
    assert expired == ["2026-12-19 09:00"]
    due, expired = due_slots(["09:00", "13:00"], now, ["2026-12-19 13:00", "2026-12-19 09:00"], 90)
    assert due == [] and expired == []


def test_mark_slot_and_prune():
    s = State()
    s.mark_slot("page1", "2026-12-10 09:00")
    s.mark_slot("page1", "2026-12-19 09:00")
    s.mark_slot("page1", "2026-12-19 09:00")
    s.prune_slots(datetime(2026, 12, 19, tzinfo=IST))
    assert s.slots_done("page1") == ["2026-12-19 09:00"]


def test_posted_txt_dedup_and_idempotency(tmp_path):
    from src.state import append_posted_log, load_posted_log
    p = str(tmp_path / "posted.txt")
    append_posted_log(p, "page1", "fid1", "My_Reel.mp4", "posted", "https://ig/1")
    append_posted_log(p, "page1", "fid1", "My_Reel.mp4", "posted", "https://ig/1")  # duplicate ignored
    append_posted_log(p, "page1", "fid2", "Skip_Reel.mp4", "skipped")
    ids, names = load_posted_log(p)
    assert ids == {"fid1", "fid2"}
    assert names == {"my_reel.mp4", "skip_reel.mp4"}
    lines = open(p, encoding="utf-8").read().splitlines()
    assert len(lines) == 3  # header + 2 entries
    assert lines[1].endswith("(posted)")
    assert lines[2].endswith("(skipped)")
