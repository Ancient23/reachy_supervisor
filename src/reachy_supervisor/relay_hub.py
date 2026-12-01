"""Notes for sessions on other machines.

Each other machine runs a small relay (see `hooks/install_hooks.py --relay`).
The relay polls this hub. The hub gives it the notes that wait for its
machine, and the relay delivers them with its local `claude` command.

The hub only queues notes. It cannot make a relay run any other command.
"""

from __future__ import annotations
import time
import uuid
import threading
from typing import Any, Optional
from dataclasses import dataclass

from .claude_cli import LiveSession


FRESH_SECONDS = 60.0
MAX_QUEUE = 20
MAX_SESSIONS = 50


@dataclass
class _Pending:
    note_id: str
    machine: str
    target: str
    note: str
    done: threading.Event
    ok: bool = False
    error: str = ""


class RelayHub:
    """Thread-safe queue of notes and the live sessions each relay reports."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._sessions: dict[str, tuple[float, list[LiveSession]]] = {}
        self._queues: dict[str, list[_Pending]] = {}
        self._waiting: dict[str, _Pending] = {}

    # -- called by the relay routes ----------------------------------------

    def update(self, machine: str, rows: Any, now: Optional[float] = None) -> None:
        """Record the live sessions that a relay reports."""
        now = time.time() if now is None else now
        sessions = []
        for row in rows if isinstance(rows, list) else []:
            if isinstance(row, dict) and row.get("name") and row.get("session_id"):
                sessions.append(
                    LiveSession(
                        name=str(row["name"])[:80],
                        session_id=str(row["session_id"])[:64],
                        cwd=str(row.get("cwd") or "")[:400],
                        kind=str(row.get("kind") or "")[:20],
                        status=str(row.get("status") or "")[:20],
                    )
                )
        with self._lock:
            self._sessions[machine] = (now, sessions[:MAX_SESSIONS])

    def take(self, machine: str) -> list[dict[str, str]]:
        """Return and remove the notes that wait for *machine*."""
        with self._lock:
            pending = self._queues.pop(machine, [])
        return [{"id": p.note_id, "target": p.target, "note": p.note} for p in pending]

    def set_result(self, note_id: str, ok: bool, error: str = "") -> None:
        """Record what the relay reports for one note."""
        with self._lock:
            pending = self._waiting.pop(note_id, None)
        if pending is not None:
            pending.ok = bool(ok)
            pending.error = str(error)[:200]
            pending.done.set()

    # -- called by the supervisor -------------------------------------------

    def machines(self, now: Optional[float] = None) -> list[str]:
        """Return the machines whose relay reported in the last minute."""
        now = time.time() if now is None else now
        with self._lock:
            return sorted(m for m, (seen, _) in self._sessions.items() if now - seen <= FRESH_SECONDS)

    def live_sessions(self, machine: str, now: Optional[float] = None) -> list[LiveSession]:
        """Return the live sessions of *machine*, or an empty list if its relay is silent."""
        now = time.time() if now is None else now
        with self._lock:
            seen, sessions = self._sessions.get(machine, (0.0, []))
            return list(sessions) if now - seen <= FRESH_SECONDS else []

    def send(self, machine: str, target: str, note: str, *, timeout: float = 45.0) -> tuple[bool, str]:
        """Queue a note for *machine* and wait for its relay to report. Return (ok, error)."""
        pending = _Pending(uuid.uuid4().hex, machine, target, note, threading.Event())
        with self._lock:
            queue = self._queues.setdefault(machine, [])
            if len(queue) >= MAX_QUEUE:
                return False, "too many notes wait for that machine"
            queue.append(pending)
            self._waiting[pending.note_id] = pending
        if not pending.done.wait(timeout):
            with self._lock:
                self._waiting.pop(pending.note_id, None)
                queue = self._queues.get(machine, [])
                if pending in queue:
                    queue.remove(pending)
            return False, "the relay on that machine did not answer"
        return pending.ok, pending.error
