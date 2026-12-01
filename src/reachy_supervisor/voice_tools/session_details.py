"""Voice tool: what one Claude Code session was asked to do and what it reported."""

from typing import Any, Dict

from reachy_supervisor.runtime import get_supervisor
from reachy_mini_conversation_app.tools.core_tools import Tool, ToolDependencies


class SessionDetails(Tool):
    """Return the task and the last report of one coding session."""

    name = "session_details"
    description = (
        "Get the details of one Claude Code session: its task, its state and its last report. "
        "Use it when the user asks what a session did, what the result was, what changed, or why it stopped. "
        "Then tell the user the important facts from the report in a maximum of three short sentences."
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "project": {
                "type": "string",
                "description": "The project name. Leave it empty for the most recent session.",
            },
        },
        "required": [],
    }

    async def __call__(self, deps: ToolDependencies, **kwargs: Any) -> Dict[str, Any]:
        """Return the details text of the best matching session."""
        project = str(kwargs.get("project") or "").strip()
        return {"details": get_supervisor().details(project)}
