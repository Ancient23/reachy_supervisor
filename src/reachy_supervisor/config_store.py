"""Read and write what the dashboard can edit: settings, the persona and the task prompts.

Nothing here writes into the installed package. Edits go to the app's data
folder (the "instance" folder):

    .env                              settings
    profiles/supervisor/profile.md    the persona and its tools
    prompts/<mode>.md                 a task prompt that replaces the packaged one

This module imports nothing from the robot or the conversation app.
"""

from __future__ import annotations
import re
import hashlib
import secrets
import tomllib
from typing import Any, Mapping, Optional
from pathlib import Path

from .claude_cli import MODES, PROMPTS_DIR, VALID_PERMISSION_MODES


PACKAGED_PROFILES_DIR = Path(__file__).parent / "profiles"
PROFILE_NAME = "supervisor"
HASH_FILE = ".packaged-hash"
MAX_TEXT_CHARS = 20000

# Tools the persona editor offers. A tool that is in the profile file but not here is kept and shown too.
TOOL_CATALOG: dict[str, str] = {
    "supervisor_status": "The state of all sessions on all machines.",
    "session_details": "The task and the last report of one session.",
    "start_task": "Starts a task: one agent, swarm, or plan only.",
    "message_session": "Continues a session that Reachy started.",
    "note_session": "Sends a note to a session that you run.",
    "play_emotion": "Plays an emotion from the emotions library.",
    "stop_emotion": "Stops an emotion.",
    "dance": "Plays a dance from the dances library.",
    "stop_dance": "Stops a dance.",
    "move_head": "Moves the head in a direction.",
    "idle_do_nothing": "Lets Reachy stay still when it is idle.",
    "volume_control": "Reads or changes the speaker and microphone volume.",
    "robot_status": "Reports the robot's own state.",
    "head_tracking": "Follows a face with the head. It uses the camera.",
    "go_to_sleep": "Puts Reachy to sleep and STOPS this app. Reachy then misses all alerts.",
}

SETTING_KEYS = {
    "speak": "SUPERVISOR_SPEAK",
    "min_turn_seconds": "SUPERVISOR_MIN_TURN_SECONDS",
    "projects_root": "SUPERVISOR_PROJECTS_ROOT",
    "permission_mode": "SUPERVISOR_PERMISSION_MODE",
    "orchestrator_model": "SUPERVISOR_ORCHESTRATOR_MODEL",
    "messenger_model": "SUPERVISOR_MESSENGER_MODEL",
    "telegram_token": "TELEGRAM_BOT_TOKEN",
    "telegram_chat_id": "TELEGRAM_CHAT_ID",
    "hook_token": "SUPERVISOR_HOOK_TOKEN",
}


class ConfigError(ValueError):
    """Raised when a value from the dashboard is not valid."""


# -- settings (.env) ---------------------------------------------------------


def validate_settings(changes: Mapping[str, Any]) -> dict[str, str]:
    """Check dashboard values and return them as environment variable text. Raises ConfigError."""
    env: dict[str, str] = {}
    for name, value in changes.items():
        if name not in SETTING_KEYS:
            raise ConfigError(f"'{name}' is not a setting.")
        key = SETTING_KEYS[name]
        if name == "speak":
            env[key] = "1" if bool(value) else "0"
            continue
        text = str(value if value is not None else "").strip()
        if "\n" in text or "\r" in text or len(text) > 400:
            raise ConfigError(f"The value for '{name}' is not valid.")
        if name == "min_turn_seconds":
            try:
                seconds = float(text)
            except ValueError:
                raise ConfigError("The number of seconds must be a number.") from None
            if not 0 <= seconds <= 86400:
                raise ConfigError("The number of seconds must be between 0 and 86400.")
            text = f"{seconds:g}"
        elif name == "projects_root":
            if not text or not Path(text).expanduser().is_dir():
                raise ConfigError("The projects folder does not exist.")
        elif name == "permission_mode":
            if text not in VALID_PERMISSION_MODES:
                raise ConfigError(f"The permission mode must be one of {', '.join(sorted(VALID_PERMISSION_MODES))}.")
        elif name in ("orchestrator_model", "messenger_model"):
            if re.fullmatch(r"[A-Za-z0-9._\[\]-]{0,60}", text) is None:
                raise ConfigError("A model name can hold letters, digits, dots, dashes and brackets.")
            if name == "messenger_model" and not text:
                text = "haiku"
        elif name == "telegram_chat_id":
            if text and re.fullmatch(r"-?\d{1,20}", text) is None:
                raise ConfigError("The Telegram chat id is a number.")
        elif name == "telegram_token":
            if text and re.fullmatch(r"[A-Za-z0-9:_-]{20,120}", text) is None:
                raise ConfigError("The Telegram bot token does not look right.")
        elif name == "hook_token":
            if text == "generate":
                text = secrets.token_hex(24)
            elif text and re.fullmatch(r"[A-Za-z0-9._~-]{16,120}", text) is None:
                raise ConfigError("The token must be 16 to 120 letters, digits, dots, dashes or underscores.")
        env[key] = text
    return env


def update_env_file(path: Path, values: Mapping[str, str]) -> None:
    """Set KEY=value lines in a .env file. Other lines and comments stay as they are."""
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    remaining = dict(values)
    output = []
    for line in lines:
        match = re.match(r"\s*([A-Za-z_][A-Za-z0-9_]*)\s*=", line)
        if match and match.group(1) in remaining:
            key = match.group(1)
            output.append(f"{key}={remaining.pop(key)}")
        else:
            output.append(line)
    output.extend(f"{key}={value}" for key, value in remaining.items())
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text("\n".join(output) + "\n", encoding="utf-8")
    temporary.replace(path)


# -- persona (profile.md) ----------------------------------------------------


def _digest(text: str) -> str:
    return hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def packaged_profile_text() -> str:
    """Return the persona file that ships with the app."""
    return (PACKAGED_PROFILES_DIR / PROFILE_NAME / "profile.md").read_text(encoding="utf-8")


def sync_default_profile(profiles_dir: Path) -> Path:
    """Make sure the editable persona file exists, and follow the packaged one until the user edits it.

    Returns the folder to give to the conversation app as its profiles folder.
    """
    target_dir = profiles_dir / PROFILE_NAME
    target = target_dir / "profile.md"
    marker = target_dir / HASH_FILE
    packaged = packaged_profile_text()
    target_dir.mkdir(parents=True, exist_ok=True)
    if not target.is_file():
        target.write_text(packaged, encoding="utf-8")
        marker.write_text(_digest(packaged), encoding="utf-8")
        return profiles_dir
    copied_from = marker.read_text(encoding="utf-8").strip() if marker.is_file() else ""
    current = target.read_text(encoding="utf-8")
    untouched = bool(copied_from) and _digest(current) == copied_from
    if untouched and copied_from != _digest(packaged):  # the app was updated, and the user never edited the file
        target.write_text(packaged, encoding="utf-8")
        marker.write_text(_digest(packaged), encoding="utf-8")
    return profiles_dir


def split_profile(text: str) -> tuple[dict[str, Any], str]:
    """Split a profile file into its TOML header and its prompt."""
    match = re.match(r"\s*\+\+\+\s*\n(.*?)\n\+\+\+\s*\n?(.*)\Z", text.replace("\r\n", "\n"), flags=re.DOTALL)
    if not match:
        return {}, text.strip()
    try:
        header = tomllib.loads(match.group(1))
    except tomllib.TOMLDecodeError:
        header = {}
    return header, match.group(2).strip()


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, list):
        items = "".join(f"  {_toml_value(item)},\n" for item in value)
        return "[\n" + items + "]"
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def join_profile(header: Mapping[str, Any], prompt: str) -> str:
    """Build a profile file from a header and a prompt."""
    lines = [f"{key} = {_toml_value(value)}" for key, value in header.items() if not isinstance(value, dict)]
    return "+++\n" + "\n".join(lines) + "\n+++\n\n" + prompt.strip() + "\n"


def read_persona(profiles_dir: Path) -> dict[str, Any]:
    """Return the persona for the editor: the prompt, the tools and if it is the packaged default."""
    path = profiles_dir / PROFILE_NAME / "profile.md"
    text = path.read_text(encoding="utf-8") if path.is_file() else packaged_profile_text()
    header, prompt = split_profile(text)
    enabled = [str(tool) for tool in header.get("default_tools") or []]
    names = list(TOOL_CATALOG) + [tool for tool in enabled if tool not in TOOL_CATALOG]
    return {
        "prompt": prompt,
        "tools": [{"name": n, "on": n in enabled, "what": TOOL_CATALOG.get(n, "A tool from the profile file.")} for n in names],
        "is_default": _digest(text) == _digest(packaged_profile_text()),
    }


def write_persona(profiles_dir: Path, prompt: str, tools: list[str]) -> None:
    """Save the persona prompt and its tool list. Raises ConfigError on bad input."""
    prompt = (prompt or "").replace("\r\n", "\n").strip()
    if not prompt:
        raise ConfigError("The persona text is empty.")
    if len(prompt) > MAX_TEXT_CHARS:
        raise ConfigError("The persona text is too long.")
    clean = []
    for tool in tools:
        name = str(tool).strip()
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,80}", name) is None:
            raise ConfigError(f"'{name}' is not a valid tool name.")
        if name not in clean:
            clean.append(name)
    path = profiles_dir / PROFILE_NAME / "profile.md"
    header, _ = split_profile(path.read_text(encoding="utf-8") if path.is_file() else packaged_profile_text())
    header = {"schema_version": header.get("schema_version", 1), **header, "default_tools": clean}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(join_profile(header, prompt), encoding="utf-8")


def restore_persona(profiles_dir: Path) -> None:
    """Put the packaged persona back."""
    target_dir = profiles_dir / PROFILE_NAME
    target_dir.mkdir(parents=True, exist_ok=True)
    packaged = packaged_profile_text()
    (target_dir / "profile.md").write_text(packaged, encoding="utf-8")
    (target_dir / HASH_FILE).write_text(_digest(packaged), encoding="utf-8")


# -- task prompts ------------------------------------------------------------


def read_prompts(prompts_dir: Optional[Path]) -> dict[str, dict[str, Any]]:
    """Return the three task prompts and if each one is the packaged default."""
    result = {}
    for mode in MODES:
        override = prompts_dir / f"{mode}.md" if prompts_dir is not None else None
        custom = override is not None and override.is_file()
        source = override if custom and override is not None else PROMPTS_DIR / f"{mode}.md"
        result[mode] = {"text": source.read_text(encoding="utf-8").strip(), "is_default": not custom}
    return result


def write_prompt(prompts_dir: Path, mode: str, text: str) -> None:
    """Save a task prompt that replaces the packaged one. It must contain {task}."""
    if mode not in MODES:
        raise ConfigError(f"The mode must be one of {', '.join(MODES)}.")
    text = (text or "").replace("\r\n", "\n").strip()
    if "{task}" not in text:
        raise ConfigError("The prompt must contain {task}. Reachy puts the spoken task there.")
    if len(text) > MAX_TEXT_CHARS:
        raise ConfigError("The prompt is too long.")
    prompts_dir.mkdir(parents=True, exist_ok=True)
    (prompts_dir / f"{mode}.md").write_text(text + "\n", encoding="utf-8")


def restore_prompt(prompts_dir: Path, mode: str) -> None:
    """Remove the user's version of a task prompt, so the packaged one is used."""
    if mode not in MODES:
        raise ConfigError(f"The mode must be one of {', '.join(MODES)}.")
    (prompts_dir / f"{mode}.md").unlink(missing_ok=True)
