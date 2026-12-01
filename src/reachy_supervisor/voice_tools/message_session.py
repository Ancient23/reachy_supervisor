"""Voice tool: give a new instruction or a question to a session that Reachy started."""

import asyncio
from typing import Any, Dict

from reachy_supervisor.runtime import get_supervisor
from reachy_supervisor.claude_cli import TaskError
from reachy_mini_conversation_app.tools.core_tools import Tool, ToolDependencies


class MessageSession(Tool):
    """Send a follow-up message to a coding session."""

    name = "message_session"
    description = (
        "Send a new instruction or a question to a Claude Code session that you started with start_task. "
        "Use it when the user wants a session to do more work, to change something, or to answer a question "
        "that its last report does not answer. The answer comes later as a status update."
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "project": {"type": "string", "description": "The project name of the session."},
            "message": {"type": "string", "description": "The instruction or question, with all the user's detail."},
        },
        "required": ["project", "message"],
    }

    async def __call__(self, deps: ToolDependencies, **kwargs: Any) -> Dict[str, Any]:
        """Send the message and report the result."""
        project = str(kwargs.get("project") or "").strip()
        message = str(kwargs.get("message") or "").strip()
        if not message:
            return {"error": "The message is empty. Ask the user what to send."}
        try:
            # A session that Reachy did not start gets the message as a note.
            spoken = await asyncio.to_thread(get_supervisor().message, project, message)
        except TaskError as exc:
            return {"error": str(exc)}
        return {"status": "sent", "spoken": spoken}
