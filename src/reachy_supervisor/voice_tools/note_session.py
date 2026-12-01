"""Voice tool: deliver a note to a live session, including one the user runs in a terminal."""

import asyncio
from typing import Any, Dict

from reachy_supervisor.runtime import get_supervisor
from reachy_supervisor.claude_cli import TaskError
from reachy_mini_conversation_app.tools.core_tools import Tool, ToolDependencies


class NoteSession(Tool):
    """Send a note to a live coding session on this machine."""

    name = "note_session"
    description = (
        "Deliver a note from the user to a live Claude Code session, for example a session that the user "
        "runs in a terminal on this machine or on another machine. Use it for sessions that you did not "
        "start with start_task. The session reads the note as a message relayed by you. "
        "It can take about twenty seconds."
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "project": {"type": "string", "description": "The project name or the session name."},
            "note": {"type": "string", "description": "The user's words for that session, with no changes."},
            "machine": {
                "type": "string",
                "description": "The machine name, only when the user names one, for example 'laptop'.",
            },
        },
        "required": ["project", "note"],
    }

    async def __call__(self, deps: ToolDependencies, **kwargs: Any) -> Dict[str, Any]:
        """Deliver the note and report the result."""
        project = str(kwargs.get("project") or "").strip()
        note = str(kwargs.get("note") or "").strip()
        if not project or not note:
            return {"error": "Ask the user which session and what the note is."}
        try:
            machine = str(kwargs.get("machine") or "").strip()
            spoken = await asyncio.to_thread(get_supervisor().send_note, project, note, machine)
        except TaskError as exc:
            return {"error": str(exc)}
        return {"status": "sent", "spoken": spoken}
