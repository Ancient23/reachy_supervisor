"""The supervisor: receives hook events, then speaks and sends chat messages."""

from __future__ import annotations
import os
import re
import json
import queue
import logging
import tempfile
import threading
from typing import Any, Mapping, Callable, Optional
from pathlib import Path
from dataclasses import dataclass

from . import speaker, claude_cli
from .store import WORKING, NEEDS_YOU, DEFAULT_MIN_TURN_SECONDS, Announcement, SessionStore
from .status import chat_line, details_text, summary_line, announcement_line
from .telegram import TelegramChat
from .relay_hub import RelayHub


logger = logging.getLogger(__name__)


def _fold(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())

HELP_TEXT = (
    "Send 'status' for the state of all sessions.\n"
    "Send 'details <project>' for the task and the last report of a session.\n"
    "Send '<project>: <message>' to send a message to a session. A session that Reachy started continues "
    "with it. A session that you run gets it as a note."
)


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
    messenger_model: str = "haiku"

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
            messenger_model=(env.get("SUPERVISOR_MESSENGER_MODEL") or "haiku").strip(),
        )


class Supervisor:
    """Owns the session store and delivers announcements."""

    def __init__(
        self,
        settings: Optional[Settings] = None,
        *,
        say: Callable[[str], bool] = speaker.say,
        chat: Optional[TelegramChat] = None,
        state_path: Optional[Path] = None,
    ) -> None:
        self.settings = settings or Settings.from_env()
        self.store = SessionStore(min_turn_seconds=self.settings.min_turn_seconds)
        self._state_path = state_path
        # The helper sessions that deliver notes run here. Their own hook events are dropped.
        base = state_path.parent if state_path is not None else Path(tempfile.gettempdir()) / "reachy_supervisor"
        self.messenger_dir = base / "messenger"
        self.store.ignore_cwd(str(self.messenger_dir))
        self.relays = RelayHub()
        self.relay_timeout = 45.0
        self._load_state()
        self.chat = chat or TelegramChat(self.settings.telegram_token, self.settings.telegram_chat_id)
        self._say = say
        self._outbox: "queue.Queue[Optional[Announcement]]" = queue.Queue()
        self._worker: Optional[threading.Thread] = None

    # -- saved state ---------------------------------------------------------

    def _load_state(self) -> None:
        if self._state_path is None or not self._state_path.is_file():
            return
        try:
            self.store.load(json.loads(self._state_path.read_text(encoding="utf-8")))
        except (OSError, ValueError) as exc:
            logger.warning("Could not read saved sessions: %s", type(exc).__name__)

    def save_state(self) -> None:
        """Write the sessions to the state file, so a restart keeps the reports."""
        if self._state_path is None:
            return
        try:
            temporary = self._state_path.with_suffix(".tmp")
            temporary.write_text(json.dumps(self.store.dump()), encoding="utf-8")
            temporary.replace(self._state_path)
        except OSError as exc:
            logger.warning("Could not save sessions: %s", type(exc).__name__)

    # -- events in -----------------------------------------------------------

    def handle_event(self, event: Mapping[str, Any], machine: str = "local") -> Optional[Announcement]:
        """Apply one hook event. Queue an announcement if the user must hear it."""
        announcement = self.store.apply_event(event, machine=machine)
        self.save_state()
        if announcement is not None:
            self._outbox.put(announcement)
        return announcement

    def handle_chat_text(self, text: str) -> None:
        """Answer one chat message from the user."""
        clean = text.strip().lstrip("/")
        lowered = clean.lower()
        if lowered in {"status", "s"}:
            self.chat.send(self.summary())
            return
        if lowered == "details" or lowered.startswith("details "):
            self.chat.send(self.details(clean[len("details") :].strip()))
            return
        project, separator, message = clean.partition(":")
        if separator and project.strip() and message.strip() and " " not in project.strip():
            try:
                self.chat.send(self.message(project.strip(), message.strip()))
            except claude_cli.TaskError as exc:
                self.chat.send(str(exc))
            return
        self.chat.send(HELP_TEXT)

    # -- reads ---------------------------------------------------------------

    def summary(self) -> str:
        """Return the status of all sessions in one or two sentences."""
        return summary_line(self.store.sessions())

    def details(self, project: str = "") -> str:
        """Return the task and the last report of one session."""
        session = self.store.find(project)
        if session is None:
            return f"No session matches '{project}'." if project else "No sessions are known."
        return details_text(session)

    # -- follow-up messages --------------------------------------------------

    def send_note(self, project: str, note: str, machine: str = "") -> str:
        """Deliver a note to a live session, including one the user runs in a terminal.

        The session reads the note as a message from another session. It is not
        the same as text that the user types into that session. A session on
        another machine is reached through the relay that runs there.
        """
        known = self.store.find(project)
        preferred = known.session_id if known else ""
        wanted_machine = _fold(machine)
        relays = [m for m in self.relays.machines() if not wanted_machine or wanted_machine in _fold(m)]
        local_ok = not wanted_machine or wanted_machine in {"this", "local", "here", "thispc", "thismachine"}

        # 1. The exact session that the hooks know, on the machine where it runs.
        for name in relays:
            hit = claude_cli.pick_live_session(self.relays.live_sessions(name), "", preferred_session_id=preferred)
            if hit is not None:
                return self._send_remote_note(name, hit.name, note)
        # 2. A session on this machine.
        if local_ok:
            target = claude_cli.pick_live_session(claude_cli.list_live_sessions(), project, preferred_session_id=preferred)
            if target is not None:
                claude_cli.send_note(target.name, note, self.messenger_dir, model=self.settings.messenger_model)
                return f"The note is sent to the {target.name} session."
        # 3. A session on another machine, found by name.
        for name in relays:
            hit = claude_cli.pick_live_session(self.relays.live_sessions(name), project)
            if hit is not None:
                return self._send_remote_note(name, hit.name, note)
        where = f"on {machine}" if machine else "on this machine or on a machine with a relay"
        raise claude_cli.TaskError(f"No live session {where} matches '{project}'.")

    def _send_remote_note(self, machine: str, target: str, note: str) -> str:
        ok, error = self.relays.send(machine, target, note, timeout=self.relay_timeout)
        if not ok:
            raise claude_cli.TaskError(f"The note did not reach {target} on {machine}: {error or 'unknown error'}.")
        return f"The note is sent to the {target} session on {machine}."

    def message(self, project: str, message: str) -> str:
        """Send a message the best way: a follow-up to Reachy's own idle session, else a note."""
        session = self.store.find(project)
        if session is not None and session.started_by_reachy and session.state not in (WORKING, NEEDS_YOU):
            return self.send_followup(project, message)
        return self.send_note(project, message)

    def send_followup(self, project: str, message: str) -> str:
        """Send a new message to a session that Reachy started. Raises TaskError if it cannot."""
        session = self.store.find(project)
        if session is None:
            raise claude_cli.TaskError(f"No session matches '{project}'.")
        if not session.started_by_reachy:
            raise claude_cli.TaskError(
                f"I did not start the {session.project} session, so I cannot continue it. I can send it a note."
            )
        if session.state == WORKING:
            raise claude_cli.TaskError(f"{session.project} is in progress. Send the message after it stops.")
        if session.state == NEEDS_YOU:
            raise claude_cli.TaskError(f"{session.project} waits for a permission. Open the session to answer it.")
        claude_cli.send_followup(session.session_id, message, Path(session.cwd))
        self.store.mark_working(session.session_id, task=message)
        self.save_state()
        return f"{session.project}: the message is sent. The session is in progress."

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
        self.store.expect_spawn(str(project_dir), task=task)
        return claude_cli.start_task(request)

    # -- delivery ------------------------------------------------------------

    def deliver(self, announcement: Announcement) -> str:
        """Speak one announcement and send it to chat. Return the spoken line."""
        line = announcement_line(announcement)
        if self.settings.speak:
            self._say(line)
        self.chat.send(chat_line(announcement))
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
