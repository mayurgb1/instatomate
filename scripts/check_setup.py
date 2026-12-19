"""Pre-flight check: verifies every credential BEFORE you deploy.

Usage (PowerShell):  python -m scripts.check_setup --env-file .env
The .env file (git-ignored) holds KEY=VALUE lines; GOOGLE_SERVICE_ACCOUNT_JSON may
instead be given as GOOGLE_SERVICE_ACCOUNT_FILE=path\\to\\key.json.
"""
from __future__ import annotations

import argparse
import os
import sys

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from src.config import load_config  # noqa: E402

OK, BAD = "  [OK]  ", "  [FAIL]"


def load_env_file(path: str) -> None:
    if not os.path.exists(path):
        return
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"'))
    sa_file = os.environ.get("GOOGLE_SERVICE_ACCOUNT_FILE")
    if sa_file and not os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON"):
        os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"] = open(sa_file, encoding="utf-8").read()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--env-file", default=".env")
    ap.add_argument("--send-test", action="store_true", help="send a test Telegram message")
    load_env_file(ap.parse_args().env_file)
    args = ap.parse_args()
    cfg = load_config()
    fails = 0

    def check(name, fn):
        nonlocal fails
        try:
            print(OK, name, "-", fn())
        except Exception as exc:  # noqa: BLE001
            fails += 1
            print(BAD, name, "-", exc)

    print("Telegram")
    def tg():
        r = requests.get(f"https://api.telegram.org/bot{cfg.telegram_token}/getMe", timeout=30).json()
        if not r.get("ok"):
            raise RuntimeError(r.get("description"))
        if not cfg.telegram_user_id:
            raise RuntimeError("TELEGRAM_USER_ID missing")
        wh = requests.get(f"https://api.telegram.org/bot{cfg.telegram_token}/getWebhookInfo", timeout=30).json()
        if wh.get("result", {}).get("url"):
            raise RuntimeError("a webhook is set – call deleteWebhook first")
        if args.send_test:
            from src.telegram import TelegramClient
            TelegramClient(cfg.telegram_token).send_message(cfg.telegram_user_id, "✅ Instatomate setup test")
        return f"bot @{r['result']['username']}"
    check("bot token / user id", tg)

    print("Google Drive")
    drive = None
    def sa():
        nonlocal drive
        from src.drive import DriveClient
        if not cfg.google_sa_info:
            raise RuntimeError("GOOGLE_SERVICE_ACCOUNT_JSON missing")
        drive = DriveClient(cfg.google_sa_info)
        return cfg.google_sa_info.get("client_email")
    check("service account", sa)
    for p in cfg.pages.values():
        def folder(p=p):
            if not p.folder_id:
                raise RuntimeError(f"{p.folder_env} missing")
            if drive is None:
                raise RuntimeError("no Drive client")
            vids = drive.list_videos(p.folder_id)
            return f"{len(vids)} video(s) pending"
        check(f"{p.key} folder", folder)

    print("Instagram")
    for p in cfg.pages.values():
        def ig(p=p):
            from src.instagram import InstagramClient
            p.require("ig_id", "token")
            c = InstagramClient(p.ig_id, p.token, cfg.graph_version)
            me = c._req("GET", "me", fields="user_id,username")
            if str(me.get("user_id")) != p.ig_id and str(me.get("id")) != p.ig_id:
                raise RuntimeError(f"{p.ig_id_env}={p.ig_id} but token belongs to user_id={me.get('user_id')}")
            used, total = c.publishing_limit()
            return f"@{me.get('username')} quota {used}/{total}"
        check(f"{p.key} account", ig)

    print("\nAll good – ready to deploy!" if not fails else f"\n{fails} check(s) failed.")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
