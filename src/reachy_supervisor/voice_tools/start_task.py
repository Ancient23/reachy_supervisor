"""Voice tool: start a Claude Code task in a project."""

import asyncio
from typing import Any, Dict

from reachy_supervisor.runtime import get_supervisor
from reachy_supervisor.claude_cli import MODES, TaskError, list_projects, resolve_project
from reachy_mini_conversation_app.tools.core_tools import Tool, ToolDependencies


_MODE_WORDS = {
    "single": "one agent",
    "swarm": "a swarm with an orchestrator, a maximum of five implementors and a reviewer",
    "plan": "a planning run that writes waves and rows and changes no code",
}


class StartTask(Tool):
    """Start a Claude Code background session for a coding task."""

    name = "start_task"
    description = (
        "Start a coding task in one of the user's projects with Claude Code. "
        "Call it first with confirmed=false: it returns a readback and starts nothing. "
        "Say the readback, wait for the user to agree, then call it again with confirmed=true. "
        "If the user said 'make it so' in the request, call it with confirmed=true immediately."
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "task": {"type": "string", "description": "The task in plain language, with all the detail the user gave."},
            "project": {"type": "string", "description": "The name of the project folder."},
            "mode": {
                "type": "string",
                "enum": list(MODES),
                "description": "single = one agent. swarm = orchestrator, implementors and reviewer. plan = plan only.",
            },
            "confirmed": {"type": "boolean", "description": "True only after the user agreed or said 'make it so'."},
        },
        "required": ["task", "project"],
    }

    async def __call__(self, deps: ToolDependencies, **kwargs: Any) -> Dict[str, Any]:
        """Read the task back, or start it when it is confirmed."""
        supervisor = get_supervisor()
        task = str(kwargs.get("task") or "").strip()
        project = str(kwargs.get("project") or "").strip()
        mode = str(kwargs.get("mode") or "single").strip().lower()
        confirmed = bool(kwargs.get("confirmed"))
        root = supervisor.settings.projects_root

        if mode not in MODES:
            return {"error": f"Mode must be one of {', '.join(MODES)}."}
        if not task:
            return {"error": "The task is empty. Ask the user what to do."}
        try:
            project_dir = resolve_project(root, project)
        except TaskError as exc:
            return {"error": str(exc), "projects": list_projects(root)}

        if not confirmed:
            return {
                "status": "needs_confirmation",
                "readback": f"Project {project_dir.name}. Task: {task}. Mode: {_MODE_WORDS[mode]}. Do I start?",
            }
        try:
            started = await asyncio.to_thread(supervisor.start_task, task, project_dir.name, mode)
        except TaskError as exc:
            return {"error": str(exc)}
        return {"status": "started", "spoken": f"{project_dir.name}: the task is in progress.", "detail": started}
