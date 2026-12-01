"""Status lines in ASD-STE100 Simplified Technical English.

Rules used here: short sentences, active voice, simple present tense, one
instruction or one fact for each sentence, and no more than two sentences for
each status.
"""

from __future__ import annotations
import re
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


def plain_text(text: str) -> str:
    """Remove Markdown marks and line breaks, so the text reads well aloud."""
    text = re.sub(r"```.*?```", " ", text or "", flags=re.DOTALL)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"^\s*(?:[-*+]|\d+[.)]|#{1,6})\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"[*_`>|]", "", text)
    return " ".join(text.split())


def first_sentences(text: str, count: int = 1, max_chars: int = 220) -> str:
    """Return the first *count* sentences of *text* as plain text."""
    plain = plain_text(text)
    if not plain:
        return ""
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])", plain)
    picked = " ".join(parts[:count]).strip()
    if len(picked) > max_chars:
        picked = picked[: max_chars - 1].rstrip() + "…"
    if picked[-1] not in ".!?…":
        picked += "."
    return picked


def announcement_line(item: Announcement) -> str:
    """Return the line to speak for one announcement: two sentences at most."""
    if item.kind == KIND_NEEDS_YOU:
        detail = _clean(item.detail)
        return f"{item.project} needs you. {detail}".strip()
    if item.kind == KIND_COMPLETE:
        return f"{item.project}: the task is complete. {first_sentences(item.detail)}".strip()
    return f"{item.project}: {_clean(item.detail)}".strip()


def chat_line(item: Announcement, max_chars: int = 900) -> str:
    """Return the chat message for one announcement. It can hold more detail than speech."""
    if item.kind != KIND_COMPLETE or not item.detail.strip():
        return announcement_line(item)
    detail = plain_text(item.detail)
    if len(detail) > max_chars:
        detail = detail[: max_chars - 1].rstrip() + "…"
    return f"{item.project}: the task is complete.\n{detail}"


def details_text(session: Session, max_chars: int = 1500) -> str:
    """Return what one session was asked to do and its last report."""
    report = plain_text(session.last_message)
    if len(report) > max_chars:
        report = report[: max_chars - 1].rstrip() + "…"
    lines = [f"{session.project} on {session.machine} is {session.state.replace('_', ' ')}."]
    if session.task:
        lines.append(f"Task: {session.task}")
    if session.state == NEEDS_YOU and session.detail:
        lines.append(f"It waits for: {session.detail}")
    lines.append(f"Last report: {report}" if report else "It gave no report yet.")
    return "\n".join(lines)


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
