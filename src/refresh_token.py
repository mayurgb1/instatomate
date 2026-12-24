"""Workflow "refresh-token": refresh each page's long-lived Instagram token and
store it back into the GitHub secret using the gh CLI (authenticated by GH_PAT).

Usage: python -m src.refresh_token
Env:   GH_TOKEN (a PAT allowed to write repo secrets), GITHUB_REPOSITORY
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys

from .config import load_config
from .instagram import refresh_long_lived_token
from .log import setup_logging
from .telegram import TelegramClient, esc

log = logging.getLogger("refresh")


def set_github_secret(name: str, value: str, repo: str) -> None:
    subprocess.run(["gh", "secret", "set", name, "--repo", repo],
                   input=value, text=True, check=True, capture_output=True)


def main() -> int:
    setup_logging()
    cfg = load_config()
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if not os.environ.get("GH_TOKEN") or not repo:
        log.error("GH_TOKEN (PAT with Secrets write access) and GITHUB_REPOSITORY are required")
        return 2
    tg = TelegramClient(cfg.telegram_token) if cfg.telegram_token and cfg.telegram_user_id else None
    cs_raw = os.environ.get("CHANNELS_SECRETS_JSON", "").strip()
    cs_data: dict = json.loads(cs_raw) if cs_raw else {}
    cs_dirty = False
    report, failed = [], False
    for page in cfg.active_pages.values():
        try:
            page.require("token")
            new_token, expires_in = refresh_long_lived_token(page.token)
            print(f"::add-mask::{new_token}", flush=True)  # never show it in logs
            uses_individual = bool(os.environ.get(page.token_env, "").strip())
            if uses_individual:
                set_github_secret(page.token_env, new_token, repo)
                dest = page.token_env
            else:
                entry = cs_data.setdefault(page.key, {})
                entry["token"] = new_token
                cs_dirty = True
                dest = f"CHANNELS_SECRETS_JSON[{page.key}]"
            days = expires_in // 86400
            log.info("[%s] token refreshed, valid ~%d days; secret %s updated", page.key, days, dest)
            report.append(f"✅ {esc(page.name)}: refreshed (valid ~{days} days)")
        except Exception as exc:  # noqa: BLE001
            failed = True
            msg = str(exc)
            if isinstance(exc, subprocess.CalledProcessError):
                msg = f"gh secret set failed: {exc.stderr}"
            log.error("[%s] refresh failed: %s", page.key, msg)
            report.append(f"❌ {esc(page.name)}: <code>{esc(msg)[:500]}</code>")
    if cs_dirty:
        try:
            set_github_secret("CHANNELS_SECRETS_JSON", json.dumps(cs_data), repo)
        except Exception as exc:  # noqa: BLE001
            failed = True
            msg = f"gh secret set failed: {exc.stderr}" if isinstance(exc, subprocess.CalledProcessError) else str(exc)
            log.error("CHANNELS_SECRETS_JSON update failed: %s", msg)
            report.append(f"❌ CHANNELS_SECRETS_JSON: <code>{esc(msg)[:500]}</code>")
    if tg:
        try:
            tg.send_message(cfg.telegram_user_id, "🔑 <b>Token refresh</b>\n" + "\n".join(report))
        except Exception:  # noqa: BLE001
            log.exception("could not send Telegram report")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
