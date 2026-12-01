"""The supervisor: receives hook events, then speaks and sends chat messages."""

from __future__ import annotations
import os
import re
import json
import time
import queue
import socket
import logging
import tempfile
import threading
import collections
import urllib.request
from typing import Any, Mapping, Callable, Optional
from pathlib import Path
from dataclasses import dataclass

from . import speaker, claude_cli, config_store
from .store import WORKING, NEEDS_YOU, DEFAULT_MIN_TURN_SECONDS, Announcement, SessionStore
from .status import chat_line, details_text, summary_line, announcement_line
from .telegram import TelegramChat
from .relay_hub import RelayHub


logger = logging.getLogger(__name__)

DAEMON_RESTART_URL = "http://127.0.0.1:8000/api/apps/restart-current-app"
MAX_FEED = 60
LOCAL_NAMES = {"local", "127.0.0.1", "::1", "localhost"}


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
        self.local_machine = socket.gethostname() or "this-machine"
        self._feed: "collections.deque[dict[str, Any]]" = collections.deque(maxlen=MAX_FEED)
        self._load_state()
        self.chat = chat or TelegramChat(self.settings.telegram_token, self.settings.telegram_chat_id)
        self._say = say
        self._outbox: "queue.Queue[Optional[Announcement]]" = queue.Queue()
        self._worker: Optional[threading.Thread] = None
        self._stop_event: Optional[threading.Event] = None

    # -- saved state ---------------------------------------------------------

    def _load_state(self) -> None:
        if self._state_path is None or not self._state_path.is_file():
            return
        try:
            saved = json.loads(self._state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            logger.warning("Could not read saved sessions: %s", type(exc).__name__)
            return
        if isinstance(saved, list):  # the first file format held only the sessions
            saved = {"sessions": saved}
        if not isinstance(saved, dict):
            return
        self.store.load(saved.get("sessions"))
        self.store.load_machines(saved.get("machines"))
        for item in saved.get("feed") or []:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                self._feed.append({"t": float(item.get("t") or 0), "text": item["text"], "kind": str(item.get("kind") or "")})

    def save_state(self) -> None:
        """Write the sessions to the state file, so a restart keeps the reports."""
        if self._state_path is None:
            return
        try:
            temporary = self._state_path.with_suffix(".tmp")
            payload = {"sessions": self.store.dump(), "machines": self.store.machines(), "feed": list(self._feed)}
            temporary.write_text(json.dumps(payload), encoding="utf-8")
            temporary.replace(self._state_path)
        except OSError as exc:
            logger.warning("Could not save sessions: %s", type(exc).__name__)

    # -- settings, persona and prompts (edited in the dashboard) --------------

    @property
    def instance_dir(self) -> Optional[Path]:
        """Return the app's data folder, or None when the app runs with no saved state."""
        return self._state_path.parent if self._state_path is not None else None

    def _need_instance(self) -> Path:
        folder = self.instance_dir
        if folder is None:
            raise config_store.ConfigError("The app has no data folder, so it cannot save changes.")
        return folder

    def config_payload(self, *, local: bool) -> dict[str, Any]:
        """Return what the editors show. Tokens are sent only to a browser on this machine."""
        folder = self.instance_dir
        settings = self.settings
        return {
            "editable": local and folder is not None,
            "settings": {
                "speak": settings.speak,
                "min_turn_seconds": settings.min_turn_seconds,
                "projects_root": str(settings.projects_root),
                "permission_mode": settings.permission_mode,
                "orchestrator_model": settings.orchestrator_model,
                "messenger_model": settings.messenger_model,
                "telegram_chat_id": settings.telegram_chat_id if local else "",
                "telegram_token_set": bool(settings.telegram_token),
                "hook_token": settings.hook_token if local else "",
                "hook_token_set": bool(settings.hook_token),
            },
            "permission_modes": sorted(claude_cli.VALID_PERMISSION_MODES),
            "persona": config_store.read_persona((folder or Path()) / "profiles"),
            "prompts": config_store.read_prompts(folder / "prompts" if folder is not None else None),
        }

    def save_settings(self, changes: Mapping[str, Any]) -> None:
        """Check the values, write them to the .env file and use them at once. Raises ConfigError."""
        folder = self._need_instance()
        values = config_store.validate_settings(changes)
        if not values:
            return
        config_store.update_env_file(folder / ".env", values)
        os.environ.update(values)
        self.apply_settings(Settings.from_env())

    def apply_settings(self, settings: Settings) -> None:
        """Use new settings without a restart."""
        old = self.settings
        self.settings = settings
        self.store.min_turn_seconds = settings.min_turn_seconds
        telegram_changed = (old.telegram_token, old.telegram_chat_id) != (
            settings.telegram_token,
            settings.telegram_chat_id,
        )
        if telegram_changed:
            self.chat.stop()
            self.chat = TelegramChat(settings.telegram_token, settings.telegram_chat_id)
            if self._stop_event is not None:
                self.chat.start_polling(self.handle_chat_text, self._stop_event)

    def restart_app(self, delay: float = 0.6) -> None:
        """Ask the Reachy Mini daemon on this machine to restart the app, after the reply is sent."""

        def _ask() -> None:
            request = urllib.request.Request(DAEMON_RESTART_URL, data=b"", method="POST")
            try:
                urllib.request.urlopen(request, timeout=20).close()
            except Exception as exc:
                logger.warning("The daemon did not restart the app: %s", type(exc).__name__)

        timer = threading.Timer(delay, _ask)
        timer.daemon = True
        timer.start()

    def save_persona(self, prompt: str, tools: list[str]) -> None:
        """Save the persona. The voice session reads it when the app starts."""
        config_store.write_persona(self._need_instance() / "profiles", prompt, tools)

    def restore_persona(self) -> None:
        """Put the packaged persona back."""
        config_store.restore_persona(self._need_instance() / "profiles")

    def save_prompt(self, mode: str, text: str) -> None:
        """Save one task prompt. The next task uses it."""
        config_store.write_prompt(self._need_instance() / "prompts", mode, text)

    def restore_prompt(self, mode: str) -> None:
        """Use the packaged task prompt again."""
        config_store.restore_prompt(self._need_instance() / "prompts", mode)

    # -- dashboard data -------------------------------------------------------

    def add_feed(self, text: str, kind: str = "") -> None:
        """Add one line to the status feed that the dashboard shows."""
        self._feed.append({"t": time.time(), "text": text, "kind": kind})

    def machine_label(self, machine: str) -> str:
        """Return the display name of a machine. Hooks from this machine arrive from a loopback address."""
        return self.local_machine if machine in LOCAL_NAMES or machine == self.local_machine else machine

    def state_payload(self) -> dict[str, Any]:
        """Return everything the dashboard shows, as JSON-ready data."""
        now = time.time()
        sessions = []
        for session in self.store.sessions():
            data = session.to_dict()
            data["machine"] = self.machine_label(session.machine)
            data["is_local"] = data["machine"] == self.local_machine
            sessions.append(data)
        seen: dict[str, float] = {}
        for name, at in self.store.machines().items():
            label = self.machine_label(name)
            seen[label] = max(seen.get(label, 0.0), at)
        relays = set(self.relays.machines())
        machines = []
        for name in sorted({self.local_machine, *seen, *relays}, key=lambda n: (n != self.local_machine, n.lower())):
            local = name == self.local_machine
            machines.append(
                {
                    "name": name,
                    "is_local": local,
                    "last_event_at": seen.get(name),
                    "relay": name in relays,
                    "can": (
                        ["watch", "start tasks", "continue sessions", "send notes"]
                        if local
                        else ["watch", "send notes"] if name in relays else ["watch"]
                    ),
                }
            )
        return {
            "now": now,
            "summary": summary_line(self.store.sessions()),
            "sessions": sessions,
            "machines": machines,
            "feed": list(self._feed)[::-1],
            "projects": claude_cli.list_projects(self.settings.projects_root),
            "settings": {
                "speak": self.settings.speak,
                "telegram": self.chat.enabled,
                "min_turn_seconds": self.settings.min_turn_seconds,
                "projects_root": str(self.settings.projects_root),
                "permission_mode": self.settings.permission_mode,
                "orchestrator_model": self.settings.orchestrator_model or "your default",
                "messenger_model": self.settings.messenger_model,
                "token_set": bool(self.settings.hook_token),
            },
        }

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

    def send_note(self, project: str, note: str, machine: str = "", session_id: str = "") -> str:
        """Deliver a note to a live session, including one the user runs in a terminal.

        The session reads the note as a message from another session. It is not
        the same as text that the user types into that session. A session on
        another machine is reached through the relay that runs there.
        """
        known = self.store.get(session_id) if session_id else self.store.find(project)
        result = self._send_note(project, note, machine, known.session_id if known else "")
        if known is not None:
            self.store.note_event(known.session_id, "Note", f"Reachy sent a note: {note}")
        self.add_feed(result, "note")
        self.save_state()
        return result

    def _send_note(self, project: str, note: str, machine: str, preferred: str) -> str:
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

    def message_session(self, session_id: str, message: str, how: str = "auto") -> str:
        """Send a message to one exact session (used by the dashboard). *how*: auto, continue or note."""
        session = self.store.get(session_id)
        if session is None:
            raise claude_cli.TaskError("That session is not known.")
        can_continue = session.started_by_reachy and session.state not in (WORKING, NEEDS_YOU)
        if how == "continue" or (how == "auto" and can_continue):
            return self.send_followup(session.project, message, session_id=session_id)
        machine = "" if self.machine_label(session.machine) == self.local_machine else session.machine
        return self.send_note(session.project, message, machine, session_id=session_id)

    def send_followup(self, project: str, message: str, session_id: str = "") -> str:
        """Send a new message to a session that Reachy started. Raises TaskError if it cannot."""
        session = self.store.get(session_id) if session_id else self.store.find(project)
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
        self.store.note_event(session.session_id, "Reachy", f"Reachy continued the session: {message}")
        result = f"{session.project}: the message is sent. The session is in progress."
        self.add_feed(result, "message")
        self.save_state()
        return result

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
            prompts_override=self.instance_dir / "prompts" if self.instance_dir is not None else None,
        )
        claude_cli.build_argv(request)  # validate before the spawn is expected
        self.store.expect_spawn(str(project_dir), task=task)
        started = claude_cli.start_task(request)
        self.add_feed(f"{project_dir.name}: the task is in progress.", "task")
        return started

    # -- delivery ------------------------------------------------------------

    def deliver(self, announcement: Announcement) -> str:
        """Speak one announcement and send it to chat. Return the spoken line."""
        line = announcement_line(announcement)
        self.add_feed(line, announcement.kind)
        self.save_state()
        if self.settings.speak:
            self._say(line)
        self.chat.send(chat_line(announcement))
        return line

    def start(self, stop_event: threading.Event) -> None:
        """Start the delivery worker and the chat reader."""
        if self._worker is not None:
            return
        self._stop_event = stop_event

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
