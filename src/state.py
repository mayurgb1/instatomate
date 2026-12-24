"""Persistent bot state (state.json) and pure scheduling logic.

Item lifecycle (keyed by Drive file id, so a file can never be queued twice):

    awaiting_approval --Post--> publishing --> posted
           |                        |--> failed  (tap Post again to retry)
           |                        |--> invalid (video failed validation)
           |--Skip--> skipped
"""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timedelta, timezone

AWAITING = "awaiting_approval"
PUBLISHING = "publishing"
POSTED = "posted"
SKIPPED = "skipped"
FAILED = "failed"
UNCERTAIN = "uncertain"
INVALID = "invalid"
DRY_RUN_OK = "dry_run_ok"

TERMINAL = {POSTED, SKIPPED, INVALID}
# States from which a "Post" tap may start (or resume) publishing.
POSTABLE = {AWAITING, FAILED, UNCERTAIN, PUBLISHING, DRY_RUN_OK}
SKIPPABLE = {AWAITING, FAILED, UNCERTAIN, DRY_RUN_OK}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class State:
    def __init__(self, data: dict | None = None):
        self.data = data or {}
        self.data.setdefault("telegram_offset", 0)
        self.data.setdefault("items", {})
        self.data.setdefault("slots_done", {})
        self.data.setdefault("daily", {})

    # ---------- persistence ----------
    @classmethod
    def load(cls, path: str) -> "State":
        if not os.path.exists(path):
            return cls()
        with open(path, encoding="utf-8") as f:
            txt = f.read().strip()
        return cls(json.loads(txt) if txt else {})

    def save(self, path: str) -> None:
        """Atomic write: never leaves a half-written state.json."""
        d = os.path.dirname(os.path.abspath(path))
        fd, tmp = tempfile.mkstemp(dir=d, prefix=".state.", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=2, sort_keys=True, ensure_ascii=False)
            f.write("\n")
        os.replace(tmp, path)

    # ---------- telegram offset ----------
    @property
    def offset(self) -> int:
        return int(self.data["telegram_offset"])

    @offset.setter
    def offset(self, value: int) -> None:
        self.data["telegram_offset"] = max(self.offset, int(value))

    # ---------- items ----------
    @property
    def items(self) -> dict:
        return self.data["items"]

    def get(self, file_id: str) -> dict | None:
        return self.items.get(file_id)

    def known_ids(self, page: str) -> set[str]:
        return {fid for fid, it in self.items.items() if it.get("page") == page}

    def known_names(self, page: str) -> set[str]:
        return {str(it.get("name", "")).strip().lower()
                for it in self.items.values() if it.get("page") == page and it.get("name")}

    def add_awaiting(self, page: str, file_id: str, name: str, txt_id: str | None,
                     message_id: int | None, caption: str | None = None,
                     queued_day: str | None = None) -> bool:
        """Returns False (and changes nothing) if the file is already tracked."""
        if file_id in self.items:
            return False
        self.items[file_id] = {
            "page": page, "name": name, "txt_id": txt_id, "message_id": message_id,
            "caption": caption, "queued_day": queued_day,
            "status": AWAITING, "attempts": 0, "queued_at": _now(), "updated_at": _now(),
        }
        return True

    def mark(self, file_id: str, status: str, **extra) -> dict:
        it = self.items[file_id]
        it.update(extra)
        it["status"] = status
        it["updated_at"] = _now()
        return it

    def begin_publish(self, file_id: str) -> bool:
        it = self.get(file_id)
        if not it or it["status"] not in POSTABLE:
            return False
        it["attempts"] = int(it.get("attempts", 0)) + 1
        self.mark(file_id, PUBLISHING)
        return True

    def can_skip(self, file_id: str) -> bool:
        it = self.get(file_id)
        return bool(it) and it["status"] in SKIPPABLE

    # ---------- schedule slots ----------
    def slots_done(self, page: str) -> list[str]:
        return self.data["slots_done"].setdefault(page, [])

    def mark_slot(self, page: str, slot_key: str) -> None:
        done = self.slots_done(page)
        if slot_key not in done:
            done.append(slot_key)

    def prune_slots(self, today: datetime, keep_days: int = 3) -> None:
        cutoff = (today.date() - timedelta(days=keep_days)).isoformat()
        for page, keys in self.data["slots_done"].items():
            self.data["slots_done"][page] = [k for k in keys if k[:10] >= cutoff]
        for page, days in self.data.get("daily", {}).items():
            self.data["daily"][page] = {d: v for d, v in days.items() if d >= cutoff}

    # ---------- per-page daily counters (reset at midnight local TZ) ----------
    def _day(self, page: str, day_str: str) -> dict:
        return self.data.setdefault("daily", {}).setdefault(page, {}).setdefault(
            day_str, {"posts": 0, "prompts": 0, "empty_alerted": False}
        )

    def posts_today(self, page: str, day_str: str) -> int:
        return int(self._day(page, day_str).get("posts", 0))

    def inc_posts(self, page: str, day_str: str) -> int:
        d = self._day(page, day_str)
        d["posts"] = int(d.get("posts", 0)) + 1
        return d["posts"]

    def prompts_today(self, page: str, day_str: str) -> int:
        return int(self._day(page, day_str).get("prompts", 0))

    def inc_prompts(self, page: str, day_str: str) -> int:
        d = self._day(page, day_str)
        d["prompts"] = int(d.get("prompts", 0)) + 1
        return d["prompts"]

    def empty_alerted_today(self, page: str, day_str: str) -> bool:
        return bool(self._day(page, day_str).get("empty_alerted", False))

    def mark_empty_alerted(self, page: str, day_str: str) -> None:
        self._day(page, day_str)["empty_alerted"] = True

    def has_open_prompt(self, page: str) -> bool:
        return any(it.get("page") == page and it.get("status") == AWAITING for it in self.items.values())


def due_slots(times: list[str], now: datetime, done: list[str],
              grace_minutes: int) -> tuple[list[str], list[str]]:
    """Return (due, expired) slot keys like '2026-12-19 09:00' for `now` (tz-aware, local)."""
    due, expired = [], []
    for t in sorted(times):
        h, m = map(int, t.split(":"))
        slot = now.replace(hour=h, minute=m, second=0, microsecond=0)
        key = f"{now.date().isoformat()} {t}"
        if key in done or slot > now:
            continue
        (due if now - slot <= timedelta(minutes=grace_minutes) else expired).append(key)
    return due, expired


# ---------- posted.txt deduplication log ----------
def load_posted_log(path: str, page: str | None = None) -> tuple[set[str], set[str]]:
    """Return (file_ids, file_names_lower) recorded in posted.txt.

    When `page` is given, only rows belonging to that page are included so two
    channels can independently post files with identical names (e.g. `reel1.mp4`).
    """
    ids, names = set(), set()
    if not path or not os.path.exists(path):
        return ids, names
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = [p.strip() for p in line.split("|")]
            if len(parts) >= 5:
                # legacy: ts | status | page | id | name | link
                if parts[1] in (POSTED, SKIPPED):
                    row_page, fid, name = parts[2], parts[3], parts[4]
                else:
                    # current: ts | page | id | name | [link] (status)
                    row_page, fid, name = parts[1], parts[2], parts[3]
                if page is not None and row_page != page:
                    continue
                ids.add(fid)
                if name:
                    names.add(name.lower())
    return ids, names


def append_posted_log(path: str, page: str, file_id: str, name: str,
                      status: str, link: str = "") -> None:
    """Append one human-readable line to posted.txt with (posted) or (skipped) at the end."""
    if not path:
        return
    ids, _ = load_posted_log(path)
    if file_id in ids:
        return
    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8") as f:
            f.write("# timestamp | page | drive_file_id | filename | link (status)\n")
    safe_name = name.replace("|", "_").replace("\n", " ").strip()
    tail = f"{link} ({status})" if link else f"({status})"
    line = f"{_now()} | {page} | {file_id} | {safe_name} | {tail}\n"
    with open(path, "a", encoding="utf-8") as f:
        f.write(line)
