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
from dataclasses import asdict, dataclass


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
DEFAULT_FORGET_ENDED_SECONDS = 600.0
SPAWN_MATCH_SECONDS = 90.0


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

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-ready copy."""
        return asdict(self)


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
        self._expected_spawns: list[tuple[str, float]] = []

    # -- spawns started by voice -------------------------------------------

    def expect_spawn(self, cwd: str, now: Optional[float] = None) -> None:
        """Remember that Reachy started a session in *cwd* a moment ago."""
        now = time.time() if now is None else now
        with self._lock:
            self._expected_spawns.append((_norm_path(cwd), now))

    def _claim_spawn(self, cwd: str, now: float) -> bool:
        target = _norm_path(cwd)
        self._expected_spawns = [(c, t) for c, t in self._expected_spawns if now - t <= SPAWN_MATCH_SECONDS]
        for index, (candidate, _) in enumerate(self._expected_spawns):
            if candidate == target:
                del self._expected_spawns[index]
                return True
        return False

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
            session = self._sessions.get(session_id)
            if session is None:
                cwd = str(event.get("cwd") or "")
                session = Session(session_id=session_id, machine=machine, cwd=cwd, project=project_name(cwd))
                session.started_by_reachy = self._claim_spawn(cwd, now)
                self._sessions[session_id] = session
            elif event.get("cwd") and not session.cwd:
                session.cwd = str(event["cwd"])
                session.project = project_name(session.cwd)
            session.updated_at = now

            if name == "SessionStart":
                if session.state == ENDED:
                    session.state = IDLE
                return None

            if name == "UserPromptSubmit":
                session.state = WORKING
                session.detail = ""
                session.turn_started_at = now
                return None

            if name == "Notification":
                return self._on_notification(session, event)

            if name == "Stop":
                return self._on_stop(session, now)

            if name == "SessionEnd":
                session.state = ENDED
                session.detail = str(event.get("reason") or "")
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
            return Announcement(KIND_COMPLETE, session.session_id, session.project, session.machine)
        return None
