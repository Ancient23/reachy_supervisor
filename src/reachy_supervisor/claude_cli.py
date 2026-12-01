"""Start Claude Code background sessions with the local `claude` CLI.

This module only runs the unmodified `claude` binary that the user installed
and signed in to. It never reads Claude credentials.
"""

from __future__ import annotations
import re
import shutil
import subprocess
from typing import Optional, Sequence
from pathlib import Path
from dataclasses import dataclass


MODES = ("single", "swarm", "plan")
DEFAULT_PERMISSION_MODE = "auto"
VALID_PERMISSION_MODES = frozenset({"acceptEdits", "auto", "bypassPermissions", "default", "dontAsk", "plan"})
PROMPTS_DIR = Path(__file__).parent / "prompts"
SPAWN_TIMEOUT_SECONDS = 120.0


class TaskError(RuntimeError):
    """Raised when a task cannot be started."""


@dataclass(frozen=True)
class TaskRequest:
    """One task to start in one project folder."""

    task: str
    project_dir: Path
    mode: str = "single"
    permission_mode: str = DEFAULT_PERMISSION_MODE
    model: Optional[str] = None


def resolve_project(projects_root: Path, project: str) -> Path:
    """Return the folder of *project*, which must be a direct child of *projects_root*."""
    name = (project or "").strip()
    if not name or re.fullmatch(r"[A-Za-z0-9._ -]+", name) is None or name in {".", ".."}:
        raise TaskError(f"'{project}' is not a valid project name.")
    root = projects_root.expanduser().resolve()
    wanted = name.lower().replace(" ", "").replace("-", "").replace("_", "")
    if root.is_dir():
        for child in sorted(root.iterdir()):
            folded = child.name.lower().replace(" ", "").replace("-", "").replace("_", "")
            if child.is_dir() and folded == wanted:
                return child
    raise TaskError(f"No project named '{project}' is in {root}.")


def list_projects(projects_root: Path, limit: int = 40) -> list[str]:
    """Return the project folder names under *projects_root*."""
    root = projects_root.expanduser()
    if not root.is_dir():
        return []
    names = [c.name for c in sorted(root.iterdir()) if c.is_dir() and not c.name.startswith(".")]
    return names[:limit]


def build_prompt(mode: str, task: str, prompts_dir: Path = PROMPTS_DIR) -> str:
    """Fill the prompt template of *mode* with the task text."""
    if mode not in MODES:
        raise TaskError(f"Mode must be one of {', '.join(MODES)}.")
    text = (task or "").strip()
    if not text:
        raise TaskError("The task is empty.")
    template = (prompts_dir / f"{mode}.md").read_text(encoding="utf-8")
    return template.replace("{task}", text).strip()


def session_name(task: str) -> str:
    """Return a short session name made from the task text."""
    words = re.findall(r"[a-z0-9]+", task.lower())[:5]
    return "reachy-" + ("-".join(words) or "task")


def build_argv(request: TaskRequest, *, claude_bin: str = "claude", prompts_dir: Path = PROMPTS_DIR) -> list[str]:
    """Return the command line that starts the background session."""
    if request.permission_mode not in VALID_PERMISSION_MODES:
        raise TaskError(f"'{request.permission_mode}' is not a valid permission mode.")
    argv = [
        claude_bin,
        "--bg",
        "--name",
        session_name(request.task),
        "--permission-mode",
        request.permission_mode,
    ]
    if request.model:
        argv += ["--model", request.model]
    argv.append(build_prompt(request.mode, request.task, prompts_dir))
    return argv


def start_task(request: TaskRequest, *, claude_bin: str = "claude") -> str:
    """Start the session and return the first line the CLI prints."""
    resolved = shutil.which(claude_bin)
    if resolved is None:
        raise TaskError("The claude command is not installed on this machine.")
    argv: Sequence[str] = build_argv(request, claude_bin=resolved)
    try:
        done = subprocess.run(
            argv,
            cwd=str(request.project_dir),
            capture_output=True,
            text=True,
            timeout=SPAWN_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise TaskError(f"The claude command did not start: {type(exc).__name__}.") from exc
    if done.returncode != 0:
        tail = (done.stderr or done.stdout or "").strip().splitlines()[-1:] or ["no output"]
        raise TaskError(f"The claude command failed: {tail[0][:200]}")
    lines = (done.stdout or "").strip().splitlines()
    return lines[0] if lines else "started"
