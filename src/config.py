"""Loads config.yaml and merges secrets from environment variables."""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Mapping

import yaml

_TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class ConfigError(Exception):
    pass


@dataclass
class PageConfig:
    key: str
    name: str
    times: list[str]
    ig_id: str = ""
    token: str = ""
    folder_id: str = ""
    ig_id_env: str = ""
    token_env: str = ""
    folder_env: str = ""

    def require(self, *attrs: str) -> None:
        missing = [getattr(self, f"{a}_env") or a for a in attrs if not getattr(self, a)]
        if missing:
            raise ConfigError(f"Page '{self.key}': missing secret(s) {', '.join(missing)}")


@dataclass
class Config:
    pages: dict[str, PageConfig]
    timezone: str = "Asia/Kolkata"
    dry_run: bool = False
    state_file: str = "state.json"
    posted_log: str = "posted.txt"
    drive_cleanup: str = "delete"   # "delete" (free Drive space) or "move" (keep in posted/ folder)
    graph_host: str = "https://graph.facebook.com"
    graph_version: str = "v21.0"
    slot_grace_minutes: int = 90
    daily_post_quota: int = 3
    max_prompts_per_day: int = 10
    max_rewrites: int = 3
    approval_timeout_minutes: int = 30
    reminder_interval_minutes: int = 5
    autopost_alert_minutes: int = 15
    autopost_alert_interval_minutes: int = 4
    preconvert_ready: int = 3
    retry_attempts: int = 3
    retry_base_delay: float = 5.0
    publish_poll_interval: float = 10.0
    publish_timeout: float = 900.0
    video: dict = field(default_factory=dict)
    trends: dict = field(default_factory=dict)
    telegram_token: str = ""
    telegram_user_id: int = 0
    google_sa_info: dict | None = None
    gemini_api_key: str = ""
    caption_model: str = "gemini-3.5-flash-lite"

    def require(self, *names: str) -> None:
        missing = [n for n in names if not getattr(self, n)]
        if missing:
            raise ConfigError(f"Missing required setting(s)/secret(s): {', '.join(missing)}")


def _truthy(v: str) -> bool:
    return str(v).strip().lower() in {"1", "true", "yes", "on"}


def load_config(path: str = "config.yaml", env: Mapping[str, str] | None = None) -> Config:
    env = os.environ if env is None else env
    with open(path, encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}

    pages: dict[str, PageConfig] = {}
    for key, p in (raw.get("pages") or {}).items():
        times = []
        for t in p.get("times", []):
            if not isinstance(t, str) or not _TIME_RE.match(t):
                raise ConfigError(f"Page '{key}': invalid time {t!r}; use quoted \"HH:MM\"")
            times.append(t)
        pc = PageConfig(
            key=key,
            name=p.get("name", key),
            times=times,
            ig_id_env=p.get("ig_id_env", f"IG_{key.upper()}_ID"),
            token_env=p.get("token_env", f"IG_{key.upper()}_TOKEN"),
            folder_env=p.get("folder_env", f"DRIVE_{key.upper()}_FOLDER_ID"),
        )
        pc.ig_id = env.get(pc.ig_id_env, "").strip()
        pc.token = env.get(pc.token_env, "").strip()
        pc.folder_id = env.get(pc.folder_env, "").strip()
        pages[key] = pc
    if not pages:
        raise ConfigError("config.yaml defines no pages")

    dry = _truthy(env["DRY_RUN"]) if env.get("DRY_RUN", "").strip() else bool(raw.get("dry_run", False))

    sa_raw = env.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
    try:
        sa_info = json.loads(sa_raw) if sa_raw else None
    except json.JSONDecodeError as exc:
        raise ConfigError(f"GOOGLE_SERVICE_ACCOUNT_JSON is not valid JSON: {exc}") from exc

    uid = env.get("TELEGRAM_USER_ID", "").strip()
    if uid and not uid.lstrip("-").isdigit():
        raise ConfigError("TELEGRAM_USER_ID must be a numeric Telegram user id")

    retry = raw.get("retry") or {}
    poll = raw.get("publish_poll") or {}
    return Config(
        pages=pages,
        timezone=raw.get("timezone", "Asia/Kolkata"),
        dry_run=dry,
        state_file=raw.get("state_file", "state.json"),
        posted_log=raw.get("posted_log", "posted.txt"),
        drive_cleanup=str(raw.get("drive_cleanup", "delete")).strip().lower(),
        graph_host=raw.get("graph_api_host", "https://graph.facebook.com").rstrip("/"),
        graph_version=raw.get("graph_api_version", "v21.0"),
        slot_grace_minutes=int(raw.get("slot_grace_minutes", 90)),
        daily_post_quota=int(raw.get("daily_post_quota", 3)),
        max_prompts_per_day=int(raw.get("max_prompts_per_day", 10)),
        max_rewrites=int(raw.get("max_rewrites", 3)),
        approval_timeout_minutes=int(raw.get("approval_timeout_minutes", 30)),
        reminder_interval_minutes=int(raw.get("reminder_interval_minutes", 5)),
        autopost_alert_minutes=int(raw.get("autopost_alert_minutes", 15)),
        autopost_alert_interval_minutes=int(raw.get("autopost_alert_interval_minutes", 4)),
        preconvert_ready=int(raw.get("preconvert_ready", 3)),
        retry_attempts=int(retry.get("attempts", 3)),
        retry_base_delay=float(retry.get("base_delay_s", 5)),
        publish_poll_interval=float(poll.get("interval_s", 10)),
        publish_timeout=float(poll.get("timeout_s", 900)),
        video=raw.get("video") or {},
        trends=raw.get("trends") or {},
        telegram_token=env.get("TELEGRAM_BOT_TOKEN", "").strip(),
        telegram_user_id=int(uid) if uid else 0,
        google_sa_info=sa_info,
        gemini_api_key=env.get("GEMINI_API_KEY", "").strip(),
        caption_model=raw.get("caption_model", "gemini-3.5-flash-lite"),
    )
