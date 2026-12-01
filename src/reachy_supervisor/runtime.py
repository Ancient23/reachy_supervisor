"""The supervisor: receives hook events, then speaks and sends chat messages."""

from __future__ import annotations
import os
import queue
import logging
import threading
from typing import Any, Mapping, Callable, Optional
from pathlib import Path
from dataclasses import dataclass

from . import speaker, claude_cli
from .store import DEFAULT_MIN_TURN_SECONDS, Announcement, SessionStore
from .status import summary_line, announcement_line
from .telegram import TelegramChat


logger = logging.getLogger(__name__)

HELP_TEXT = "Send 'status' for the state of all sessions. To answer a session, open it with 'claude attach'."


@dataclass
class Settings:
    """Settings read from environment variables (see `.env.example`)."""

    telegram_token: str = ""
    telegram_chat_id: str = ""
    hook_token: str = ""
    projects_root: Path = Path.home()
    permission_mode: str = claude_cli.DEFAULT_PERMISSION_MODE
    orchestrator_model: str = ""
    min_turn_seconds: float = DEFAULT_MIN_TURN_SECONDS
    speak: bool = True

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None) -> "Settings":
        """Build settings from *env* (default: the process environment)."""
        env = os.environ if env is None else env

        def _float(name: str, default: float) -> float:
            try:
                return float(env.get(name, "") or default)
            except ValueError:
                return default

        root = (env.get("SUPERVISOR_PROJECTS_ROOT") or "").strip()
        return cls(
            telegram_token=(env.get("TELEGRAM_BOT_TOKEN") or "").strip(),
            telegram_chat_id=(env.get("TELEGRAM_CHAT_ID") or "").strip(),
            hook_token=(env.get("SUPERVISOR_HOOK_TOKEN") or "").strip(),
            projects_root=Path(root) if root else Path.home(),
            permission_mode=(env.get("SUPERVISOR_PERMISSION_MODE") or claude_cli.DEFAULT_PERMISSION_MODE).strip(),
            orchestrator_model=(env.get("SUPERVISOR_ORCHESTRATOR_MODEL") or "").strip(),
            min_turn_seconds=_float("SUPERVISOR_MIN_TURN_SECONDS", DEFAULT_MIN_TURN_SECONDS),
            speak=(env.get("SUPERVISOR_SPEAK") or "1").strip().lower() not in {"0", "false", "no", "off"},
        )


class Supervisor:
    """Owns the session store and delivers announcements."""

    def __init__(
        self,
        settings: Optional[Settings] = None,
        *,
        say: Callable[[str], bool] = speaker.say,
        chat: Optional[TelegramChat] = None,
    ) -> None:
        self.settings = settings or Settings.from_env()
        self.store = SessionStore(min_turn_seconds=self.settings.min_turn_seconds)
        self.chat = chat or TelegramChat(self.settings.telegram_token, self.settings.telegram_chat_id)
        self._say = say
        self._outbox: "queue.Queue[Optional[Announcement]]" = queue.Queue()
        self._worker: Optional[threading.Thread] = None

    # -- events in -----------------------------------------------------------

    def handle_event(self, event: Mapping[str, Any], machine: str = "local") -> Optional[Announcement]:
        """Apply one hook event. Queue an announcement if the user must hear it."""
        announcement = self.store.apply_event(event, machine=machine)
        if announcement is not None:
            self._outbox.put(announcement)
        return announcement

    def handle_chat_text(self, text: str) -> None:
        """Answer one chat message from the user."""
        if text.strip().lower().lstrip("/") in {"status", "s"}:
            self.chat.send(self.summary())
        else:
            self.chat.send(HELP_TEXT)

    # -- reads ---------------------------------------------------------------

    def summary(self) -> str:
        """Return the status of all sessions in one or two sentences."""
        return summary_line(self.store.sessions())

    # -- tasks ---------------------------------------------------------------

    def start_task(self, task: str, project: str, mode: str = "single") -> str:
        """Start a Claude Code background session. Raises TaskError on failure."""
        project_dir = claude_cli.resolve_project(self.settings.projects_root, project)
        request = claude_cli.TaskRequest(
            task=task,
            project_dir=project_dir,
            mode=mode,
            permission_mode=self.settings.permission_mode,
            model=self.settings.orchestrator_model or None,
        )
        claude_cli.build_argv(request)  # validate before the spawn is expected
        self.store.expect_spawn(str(project_dir))
        return claude_cli.start_task(request)

    # -- delivery ------------------------------------------------------------

    def deliver(self, announcement: Announcement) -> str:
        """Speak one announcement and send it to chat. Return the line."""
        line = announcement_line(announcement)
        if self.settings.speak:
            self._say(line)
        self.chat.send(line)
        return line

    def start(self, stop_event: threading.Event) -> None:
        """Start the delivery worker and the chat reader."""
        if self._worker is not None:
            return

        def _loop() -> None:
            while not stop_event.is_set():
                try:
                    item = self._outbox.get(timeout=0.5)
                except queue.Empty:
                    continue
                if item is None:
                    return
                try:
                    self.deliver(item)
                except Exception:
                    logger.exception("Could not deliver an announcement")

        self._worker = threading.Thread(target=_loop, name="supervisor-outbox", daemon=True)
        self._worker.start()
        self.chat.start_polling(self.handle_chat_text, stop_event)


_supervisor: Optional[Supervisor] = None
_lock = threading.Lock()


def get_supervisor() -> Supervisor:
    """Return the process-wide supervisor (the voice tools use it)."""
    global _supervisor
    with _lock:
        if _supervisor is None:
            _supervisor = Supervisor()
        return _supervisor


def set_supervisor(supervisor: Optional[Supervisor]) -> None:
    """Replace the process-wide supervisor (used by the app and by tests)."""
    global _supervisor
    with _lock:
        _supervisor = supervisor
