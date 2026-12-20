"""Minimal Telegram Bot API client."""
from __future__ import annotations

import html
import logging
import time

import requests

log = logging.getLogger(__name__)


class TelegramError(Exception):
    pass


def esc(s: str) -> str:
    return html.escape(s or "", quote=False)


def approval_keyboard(page: str, file_id: str) -> list[list[dict]]:
    post, skip, rewrite = f"post:{page}:{file_id}", f"skip:{page}:{file_id}", f"rewrite:{page}:{file_id}"
    if any(len(s.encode()) > 64 for s in (post, skip, rewrite)):
        raise ValueError("callback_data exceeds Telegram's 64-byte limit; use a shorter page key")
    return [
        [{"text": "✅ Post", "callback_data": post},
         {"text": "❌ Skip", "callback_data": skip}],
        [{"text": "🔄 Rewrite Caption", "callback_data": rewrite}],
    ]


def parse_callback(data: str) -> tuple[str, str, str] | None:
    parts = (data or "").split(":", 2)
    if len(parts) != 3 or parts[0] not in ("post", "skip", "rewrite") or not parts[1] or not parts[2]:
        return None
    return parts[0], parts[1], parts[2]


class TelegramClient:
    def __init__(self, token: str, session: requests.Session | None = None):
        self.base = f"https://api.telegram.org/bot{token}"
        self._token = token
        self.s = session or requests.Session()

    def _call(self, method: str, _tries: int = 3, **payload):
        try:
            r = self.s.post(f"{self.base}/{method}", json=payload, timeout=60)
            data = r.json()
        except (requests.RequestException, ValueError) as exc:
            msg = str(exc).replace(self._token, "***") if self._token else str(exc)
            raise TelegramError(f"Telegram {method} request failed: {msg}") from None
        retry_after = (data.get("parameters") or {}).get("retry_after")
        if not data.get("ok") and retry_after and _tries > 1:  # 429 flood control
            log.warning("Telegram rate limit, sleeping %ss", retry_after)
            time.sleep(min(int(retry_after), 60))
            return self._call(method, _tries=_tries - 1, **payload)
        if not data.get("ok"):
            raise TelegramError(f"Telegram {method} error: {data.get('description')}")
        return data["result"]

    def send_message(self, chat_id: int, text: str, buttons: list | None = None) -> int:
        payload = {"chat_id": chat_id, "text": text[:4096], "parse_mode": "HTML",
                   "disable_web_page_preview": True}
        if buttons:
            payload["reply_markup"] = {"inline_keyboard": buttons}
        return self._call("sendMessage", **payload)["message_id"]

    def edit_message_text(self, chat_id: int, message_id: int, text: str,
                          buttons: list | None = None) -> None:
        try:
            payload = {"chat_id": chat_id, "message_id": message_id, "text": text[:4096],
                       "parse_mode": "HTML", "disable_web_page_preview": True}
            if buttons is not None:
                payload["reply_markup"] = {"inline_keyboard": buttons}
            self._call("editMessageText", **payload)
        except TelegramError as exc:  # e.g. message too old / not modified – not fatal
            log.warning("Could not edit message %s: %s", message_id, exc)

    def answer_callback(self, callback_id: str, text: str = "") -> None:
        try:
            self._call("answerCallbackQuery", callback_query_id=callback_id, text=text[:200])
        except TelegramError as exc:  # callback may have expired – not fatal
            log.warning("answerCallbackQuery failed: %s", exc)

    def get_updates(self, offset: int, timeout: int = 0) -> list[dict]:
        if timeout:
            try:
                r = self.s.post(f"{self.base}/getUpdates", timeout=timeout + 15, json={
                    "offset": offset, "timeout": timeout,
                    "allowed_updates": ["callback_query", "message"]})
                data = r.json()
            except (requests.RequestException, ValueError) as exc:
                raise TelegramError(f"getUpdates failed: {str(exc).replace(self._token, '***')}") from None
            if not data.get("ok"):
                raise TelegramError(f"getUpdates error: {data.get('description')}")
            return data["result"]
        return self._call("getUpdates", offset=offset, timeout=0,
                          allowed_updates=["callback_query", "message"])
