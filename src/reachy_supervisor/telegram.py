"""Telegram chat: send status lines and read replies.

Uses only the standard library. The bot token and chat id come from settings.
Messages from any other chat are ignored.
"""

from __future__ import annotations
import json
import logging
import threading
import urllib.error
import urllib.request
from typing import Any, Callable, Optional


logger = logging.getLogger(__name__)

API_ROOT = "https://api.telegram.org"
LONG_POLL_SECONDS = 25


class TelegramChat:
    """Send messages to one chat and call back with each text reply."""

    def __init__(self, token: str, chat_id: str, *, timeout: float = 10.0) -> None:
        self._token = token.strip()
        self._chat_id = str(chat_id).strip()
        self._timeout = timeout
        self._offset: Optional[int] = None
        self._thread: Optional[threading.Thread] = None
        self._stopped = threading.Event()

    def stop(self) -> None:
        """Stop reading replies. The reader ends after its current wait."""
        self._stopped.set()

    @property
    def enabled(self) -> bool:
        """Return True when a token and a chat id are set."""
        return bool(self._token and self._chat_id)

    def _call(self, method: str, payload: dict[str, Any], *, timeout: Optional[float] = None) -> dict[str, Any]:
        request = urllib.request.Request(
            f"{API_ROOT}/bot{self._token}/{method}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=timeout or self._timeout) as response:
            body: dict[str, Any] = json.loads(response.read().decode("utf-8"))
        return body

    def send(self, text: str) -> bool:
        """Send one message. Return False on failure. Never raises."""
        if not self.enabled or not text.strip():
            return False
        try:
            self._call("sendMessage", {"chat_id": self._chat_id, "text": text})
            return True
        except (urllib.error.URLError, OSError, ValueError) as exc:
            logger.warning("Telegram send failed: %s", type(exc).__name__)
            return False

    def texts_from_updates(self, body: dict[str, Any]) -> list[str]:
        """Return reply texts from a getUpdates body and advance the offset."""
        texts: list[str] = []
        for update in body.get("result") or []:
            update_id = update.get("update_id")
            if isinstance(update_id, int):
                self._offset = update_id + 1
            message = update.get("message") or {}
            chat = message.get("chat") or {}
            if str(chat.get("id")) != self._chat_id:
                continue
            text = str(message.get("text") or "").strip()
            if text:
                texts.append(text)
        return texts

    def poll_once(self) -> list[str]:
        """Wait for new messages for up to LONG_POLL_SECONDS."""
        payload: dict[str, Any] = {"timeout": LONG_POLL_SECONDS, "allowed_updates": ["message"]}
        if self._offset is not None:
            payload["offset"] = self._offset
        body = self._call("getUpdates", payload, timeout=LONG_POLL_SECONDS + 10)
        return self.texts_from_updates(body)

    def start_polling(self, on_text: Callable[[str], None], stop_event: threading.Event) -> None:
        """Read replies on a daemon thread until *stop_event* is set."""
        if not self.enabled or self._thread is not None:
            return

        def _loop() -> None:
            while not stop_event.is_set() and not self._stopped.is_set():
                try:
                    for text in self.poll_once():
                        if not self._stopped.is_set():
                            on_text(text)
                except (urllib.error.URLError, OSError, ValueError) as exc:
                    logger.debug("Telegram poll failed: %s", type(exc).__name__)
                    stop_event.wait(5.0)
                except Exception:
                    logger.exception("Telegram reply handler failed")

        self._thread = threading.Thread(target=_loop, name="telegram-poll", daemon=True)
        self._thread.start()
