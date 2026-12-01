"""Status lines in ASD-STE100 Simplified Technical English.

Rules used here: short sentences, active voice, simple present tense, one
instruction or one fact for each sentence, and no more than two sentences for
each status.
"""

from __future__ import annotations
from typing import Sequence

from .store import IDLE, ENDED, WORKING, NEEDS_YOU, KIND_COMPLETE, KIND_NEEDS_YOU, Session, Announcement


MAX_DETAIL_CHARS = 140


def _clean(text: str) -> str:
    """Return one short line that ends with a full stop."""
    line = " ".join((text or "").split())
    if len(line) > MAX_DETAIL_CHARS:
        line = line[: MAX_DETAIL_CHARS - 1].rstrip() + "…"
    if line and line[-1] not in ".!?…":
        line += "."
    return line


def _names(sessions: Sequence[Session]) -> str:
    """Join project names without repeats: 'a, b and c'."""
    names: list[str] = []
    for session in sessions:
        if session.project not in names:
            names.append(session.project)
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def announcement_line(item: Announcement) -> str:
    """Return the line to speak and to send to chat for one announcement."""
    if item.kind == KIND_NEEDS_YOU:
        detail = _clean(item.detail)
        return f"{item.project} needs you. {detail}".strip()
    if item.kind == KIND_COMPLETE:
        return f"{item.project}: the task is complete."
    return f"{item.project}: {_clean(item.detail)}".strip()


def summary_line(sessions: Sequence[Session]) -> str:
    """Return a status of all sessions in one or two sentences."""
    live = [s for s in sessions if s.state != ENDED]
    if not live:
        return "No sessions are active."
    waiting = [s for s in live if s.state == NEEDS_YOU]
    working = [s for s in live if s.state == WORKING]
    idle = [s for s in live if s.state == IDLE]

    first: str
    if working:
        verb = "session is" if len(working) == 1 else "sessions are"
        first = f"{len(working)} {verb} in progress: {_names(working)}."
    elif idle:
        verb = "session is" if len(idle) == 1 else "sessions are"
        first = f"{len(idle)} {verb} idle. No work is in progress."
    else:
        first = "No work is in progress."

    if waiting:
        verb = "needs" if len({s.project for s in waiting}) == 1 else "need"
        return f"{_names(waiting)} {verb} you. {first}"
    return first
