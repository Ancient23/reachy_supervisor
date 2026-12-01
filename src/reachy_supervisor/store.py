"""Session state built from Claude Code hook events.

Pure Python with no robot or network imports, so it is easy to test.
Each machine sends its hook events to the app. This module turns them into a
list of sessions and decides which events the user must hear about.
"""

from __future__ import annotations
import re
import time
import threading
from typing import Any, Mapping, Optional
from dataclasses import field, asdict, dataclass


WORKING = "working"
NEEDS_YOU = "needs_you"
IDLE = "idle"
ENDED = "ended"

KIND_NEEDS_YOU = "needs_you"
KIND_COMPLETE = "complete"

# Notification types that mean "a person must act now".
_NEEDS_YOU_TYPES = {"permission_prompt", "elicitation_dialog", "agent_needs_input"}
# Notification types that carry no news for the user.
_QUIET_TYPES = {"idle_prompt", "auth_success", "agent_completed"}

DEFAULT_MIN_TURN_SECONDS = 120.0
DEFAULT_FORGET_ENDED_SECONDS = 12 * 3600.0
SPAWN_MATCH_SECONDS = 90.0
MAX_TASK_CHARS = 400
MAX_MESSAGE_CHARS = 4000
MAX_EVENTS = 40
MAX_EVENT_CHARS = 240


@dataclass
class Session:
    """One Claude Code session on one machine."""

    session_id: str
    machine: str = "local"
    cwd: str = ""
    project: str = ""
    state: str = IDLE
    detail: str = ""
    started_by_reachy: bool = False
    turn_started_at: Optional[float] = None
    updated_at: float = 0.0
    task: str = ""
    last_message: str = ""
    turns: int = 0
    started_at: float = 0.0
    events: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-ready copy."""
        return asdict(self)

    def add_event(self, now: float, name: str, text: str = "") -> None:
        """Keep a short history of what happened in this session, newest last."""
        self.events.append({"t": now, "name": name, "text": " ".join(text.split())[:MAX_EVENT_CHARS]})
        del self.events[:-MAX_EVENTS]


@dataclass(frozen=True)
class Announcement:
    """Something the user must hear about."""

    kind: str
    session_id: str
    project: str
    machine: str
    detail: str = ""


def project_name(cwd: str) -> str:
    """Return the last folder name of a Windows or POSIX path."""
    parts = [p for p in re.split(r"[\\/]+", (cwd or "").strip()) if p]
    return parts[-1] if parts else "unknown project"


def _norm_path(path: str) -> str:
    return re.sub(r"[\\/]+", "/", (path or "").strip()).rstrip("/").lower()


class SessionStore:
    """Thread-safe store of sessions, updated by hook events."""

    def __init__(
        self,
        *,
        min_turn_seconds: float = DEFAULT_MIN_TURN_SECONDS,
        forget_ended_seconds: float = DEFAULT_FORGET_ENDED_SECONDS,
    ) -> None:
        self.min_turn_seconds = min_turn_seconds
        self.forget_ended_seconds = forget_ended_seconds
        self._lock = threading.RLock()
        self._sessions: dict[str, Session] = {}
        self._expected_spawns: list[tuple[str, float, str]] = []
        self._ignored_cwds: set[str] = set()
        self._machines: dict[str, float] = {}

    def machines(self) -> dict[str, float]:
        """Return each machine that sent hook events and the time of its last event."""
        with self._lock:
            return dict(self._machines)

    def load_machines(self, items: Any) -> None:
        """Restore the machine times saved by :meth:`machines`."""
        with self._lock:
            for name, seen in items.items() if isinstance(items, dict) else []:
                if isinstance(name, str) and isinstance(seen, (int, float)):
                    self._machines[name] = float(seen)

    def note_event(self, session_id: str, name: str, text: str = "", now: Optional[float] = None) -> None:
        """Add an entry to a session's history that did not come from a hook (a voice or chat action)."""
        now = time.time() if now is None else now
        with self._lock:
            session = self._sessions.get(session_id)
            if session is not None:
                session.add_event(now, name, text)

    def ignore_cwd(self, cwd: str) -> None:
        """Drop all events from sessions in *cwd* (the app's own helper sessions)."""
        with self._lock:
            self._ignored_cwds.add(_norm_path(cwd))

    # -- spawns started by voice -------------------------------------------

    def expect_spawn(self, cwd: str, now: Optional[float] = None, task: str = "") -> None:
        """Remember that Reachy started a session in *cwd* a moment ago."""
        now = time.time() if now is None else now
        with self._lock:
            self._expected_spawns.append((_norm_path(cwd), now, task.strip()[:MAX_TASK_CHARS]))

    def _claim_spawn(self, cwd: str, now: float) -> Optional[str]:
        """Return the task text if Reachy started a session in *cwd*, else None."""
        target = _norm_path(cwd)
        self._expected_spawns = [s for s in self._expected_spawns if now - s[1] <= SPAWN_MATCH_SECONDS]
        for index, (candidate, _, task) in enumerate(self._expected_spawns):
            if candidate == target:
                del self._expected_spawns[index]
                return task
        return None

    def dump(self) -> list[dict[str, Any]]:
        """Return all sessions as JSON-ready dicts, to save them to a file."""
        with self._lock:
            return [asdict(s) for s in self._sessions.values()]

    def load(self, items: Any) -> int:
        """Restore sessions saved by :meth:`dump`. Bad items are skipped. Return the count."""
        known = set(Session.__dataclass_fields__)
        count = 0
        with self._lock:
            for item in items if isinstance(items, list) else []:
                if not isinstance(item, dict) or not item.get("session_id"):
                    continue
                try:
                    session = Session(**{k: v for k, v in item.items() if k in known})
                except TypeError:
                    continue
                # Work that was in progress when the app stopped has an unknown state now.
                if session.state == WORKING:
                    session.state = IDLE
                    session.turn_started_at = None
                self._sessions[session.session_id] = session
                count += 1
        return count

    def mark_working(self, session_id: str, task: str = "", now: Optional[float] = None) -> None:
        """Record that Reachy sent a follow-up message to a session."""
        now = time.time() if now is None else now
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                return
            session.state = WORKING
            session.detail = ""
            session.turn_started_at = now
            session.updated_at = now
            if task.strip():
                session.task = task.strip()[:MAX_TASK_CHARS]

    def find(self, project: str = "", now: Optional[float] = None) -> Optional[Session]:
        """Return the best session for a spoken project name, or the most recent one."""
        wanted = re.sub(r"[^a-z0-9]", "", (project or "").lower())
        candidates = self.sessions(now)
        if wanted:
            candidates = [s for s in candidates if wanted in re.sub(r"[^a-z0-9]", "", s.project.lower())]
        if not candidates:
            return None
        return max(candidates, key=lambda s: (s.state != ENDED, s.updated_at))

    # -- reads ---------------------------------------------------------------

    def sessions(self, now: Optional[float] = None) -> list[Session]:
        """Return live sessions, the ones that need the user first."""
        now = time.time() if now is None else now
        with self._lock:
            self._forget_old(now)
            order = {NEEDS_YOU: 0, WORKING: 1, IDLE: 2, ENDED: 3}
            return sorted(
                (Session(**asdict(s)) for s in self._sessions.values()),
                key=lambda s: (order.get(s.state, 9), -s.updated_at),
            )

    def get(self, session_id: str) -> Optional[Session]:
        """Return one session by id."""
        with self._lock:
            found = self._sessions.get(session_id)
            return Session(**asdict(found)) if found else None

    def _forget_old(self, now: float) -> None:
        stale = [
            key
            for key, s in self._sessions.items()
            if s.state == ENDED and now - s.updated_at > self.forget_ended_seconds
        ]
        for key in stale:
            del self._sessions[key]

    # -- writes --------------------------------------------------------------

    def apply_event(
        self,
        event: Mapping[str, Any],
        *,
        machine: str = "local",
        now: Optional[float] = None,
    ) -> Optional[Announcement]:
        """Apply one hook event. Return an announcement if the user must hear it."""
        now = time.time() if now is None else now
        session_id = str(event.get("session_id") or "").strip()
        name = str(event.get("hook_event_name") or "").strip()
        if not session_id or not name:
            return None

        with self._lock:
            if self._ignored_cwds and _norm_path(str(event.get("cwd") or "")) in self._ignored_cwds:
                return None
            self._machines[machine] = now
            session = self._sessions.get(session_id)
            if session is None:
                cwd = str(event.get("cwd") or "")
                session = Session(session_id=session_id, machine=machine, cwd=cwd, project=project_name(cwd))
                session.started_at = now
                claimed = self._claim_spawn(cwd, now)
                if claimed is not None:
                    session.started_by_reachy = True
                    session.task = claimed
                    session.state = WORKING
                    session.turn_started_at = now
                    session.add_event(now, "Reachy", f"Reachy started the task: {claimed}")
                self._sessions[session_id] = session
            elif event.get("cwd") and not session.cwd:
                session.cwd = str(event["cwd"])
                session.project = project_name(session.cwd)
            session.updated_at = now

            if name == "SessionStart":
                if session.state == ENDED:
                    session.state = IDLE
                source = str(event.get("source") or "").strip()
                session.add_event(now, name, f"Session started ({source})." if source else "Session started.")
                return None

            if name == "UserPromptSubmit":
                session.state = WORKING
                session.detail = ""
                session.turn_started_at = now
                session.turns += 1
                prompt = " ".join(str(event.get("prompt") or "").split())
                # The first prompt of a session that Reachy started is our template, so keep the spoken task.
                keep_spoken_task = session.started_by_reachy and session.turns == 1 and bool(session.task)
                if prompt and not keep_spoken_task:
                    session.task = prompt[:MAX_TASK_CHARS]
                session.add_event(now, name, f"Work started: {session.task}" if session.task else "Work started.")
                return None

            if name == "Notification":
                text = str(event.get("message") or event.get("notification_type") or "").strip()
                if not session.events or session.events[-1].get("text") != " ".join(text.split())[:MAX_EVENT_CHARS]:
                    session.add_event(now, name, text)
                return self._on_notification(session, event)

            if name == "Stop":
                message = str(event.get("last_assistant_message") or "").strip()
                if message:
                    session.last_message = message[:MAX_MESSAGE_CHARS]
                session.add_event(now, name, "Turn complete.")
                return self._on_stop(session, now)

            if name == "SessionEnd":
                session.state = ENDED
                session.detail = str(event.get("reason") or "")
                session.add_event(now, name, f"Session ended ({session.detail})." if session.detail else "Session ended.")
                return None

            # SubagentStop and unknown events only refresh `updated_at`.
            return None

    def _on_notification(self, session: Session, event: Mapping[str, Any]) -> Optional[Announcement]:
        kind = str(event.get("notification_type") or "").strip().lower()
        message = str(event.get("message") or "").strip()
        if kind in _QUIET_TYPES:
            return None
        needs_you = kind in _NEEDS_YOU_TYPES or (not kind and "permission" in message.lower())
        if not needs_you:
            return None
        repeated = session.state == NEEDS_YOU and session.detail == message
        session.state = NEEDS_YOU
        session.detail = message
        if repeated:
            return None
        return Announcement(KIND_NEEDS_YOU, session.session_id, session.project, session.machine, message)

    def _on_stop(self, session: Session, now: float) -> Optional[Announcement]:
        started = session.turn_started_at
        long_turn = started is not None and now - started >= self.min_turn_seconds
        was_working = session.state in (WORKING, NEEDS_YOU) or session.started_by_reachy
        session.state = IDLE
        session.detail = ""
        session.turn_started_at = None
        if was_working and (long_turn or session.started_by_reachy):
            return Announcement(
                KIND_COMPLETE, session.session_id, session.project, session.machine, session.last_message
            )
        return None
