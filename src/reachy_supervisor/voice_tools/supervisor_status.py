"""Voice tool: the state of all Claude Code sessions."""

from typing import Any, Dict

from reachy_supervisor.runtime import get_supervisor
from reachy_mini_conversation_app.tools.core_tools import Tool, ToolDependencies


class SupervisorStatus(Tool):
    """Report what the Claude Code sessions are doing."""

    name = "supervisor_status"
    description = (
        "Get the state of the user's Claude Code coding sessions on all machines. "
        "Use it when the user asks what is going on, what the agents are doing, or if something needs them. "
        "Say the 'spoken' text of the result with no changes."
    )
    parameters_schema = {"type": "object", "properties": {}, "required": []}

    async def __call__(self, deps: ToolDependencies, **kwargs: Any) -> Dict[str, Any]:
        """Return the summary line and the session list."""
        supervisor = get_supervisor()
        sessions = supervisor.store.sessions()
        return {
            "spoken": supervisor.summary(),
            "sessions": [
                {"project": s.project, "machine": s.machine, "state": s.state, "detail": s.detail} for s in sessions
            ],
        }
