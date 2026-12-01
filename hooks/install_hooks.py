#!/usr/bin/env python3
"""Connect the Claude Code on this machine to a Reachy Supervisor app.

Run it on each machine whose Claude Code sessions Reachy must watch. It needs
only Python 3.8 or later and no other packages.

    python install_hooks.py --host 192.168.1.20
    python install_hooks.py --host 192.168.1.20 --machine laptop --token my-secret
    python install_hooks.py --remove

It adds HTTP hooks to `~/.claude/settings.json` and keeps a backup of the file.
The hooks send session events to the app. They never block a session: the
timeout is 3 seconds and a session continues when the app is off.
"""

from __future__ import annotations
import argparse
import json
import shutil
import socket
import sys
import urllib.request
from pathlib import Path

EVENTS = ("SessionStart", "UserPromptSubmit", "Notification", "Stop", "SessionEnd")
HOOK_PATH = "/supervisor/hooks"
DEFAULT_PORT = 7860
BACKUP_SUFFIX = ".bak-reachy-supervisor"


def hook_url(host: str, port: int = DEFAULT_PORT) -> str:
    """Return the address the hooks send events to."""
    return f"http://{host}:{port}{HOOK_PATH}"


def hook_entry(url: str, machine: str = "", token: str = "") -> dict:
    """Return one hook group for one event."""
    hook: dict = {"type": "http", "url": url, "timeout": 3}
    headers = {}
    if machine:
        headers["X-Supervisor-Machine"] = machine
    if token:
        headers["X-Supervisor-Token"] = token
    if headers:
        hook["headers"] = headers
    return {"hooks": [hook]}


def _is_ours(group: object) -> bool:
    if not isinstance(group, dict):
        return False
    hooks = group.get("hooks")
    return isinstance(hooks, list) and any(
        isinstance(h, dict) and str(h.get("url", "")).endswith(HOOK_PATH) for h in hooks
    )


def remove_hooks(settings: dict) -> int:
    """Remove all Reachy Supervisor hooks from *settings*. Return how many were removed."""
    hooks = settings.get("hooks")
    if not isinstance(hooks, dict):
        return 0
    removed = 0
    for event in list(hooks):
        groups = hooks[event]
        if not isinstance(groups, list):
            continue
        kept = [g for g in groups if not _is_ours(g)]
        removed += len(groups) - len(kept)
        if kept:
            hooks[event] = kept
        else:
            del hooks[event]
    if not hooks:
        del settings["hooks"]
    return removed


def add_hooks(settings: dict, url: str, machine: str = "", token: str = "") -> None:
    """Replace any earlier Reachy Supervisor hooks in *settings* with new ones for *url*."""
    remove_hooks(settings)
    hooks = settings.setdefault("hooks", {})
    for event in EVENTS:
        hooks.setdefault(event, []).append(hook_entry(url, machine, token))


def app_answers(host: str, port: int = DEFAULT_PORT, token: str = "", timeout: float = 4.0) -> bool:
    """Return True when the Reachy Supervisor app answers at *host*."""
    request = urllib.request.Request(f"http://{host}:{port}/supervisor/sessions")
    if token:
        request.add_header("X-Supervisor-Token", token)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status == 200
    except Exception:
        return False


def main(argv: list[str] | None = None) -> int:
    """Run the installer."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--host", help="Address of the machine that runs the Reachy Supervisor app.")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--machine", default=socket.gethostname(), help="Name Reachy uses for this machine.")
    parser.add_argument("--token", default="", help="The app's SUPERVISOR_HOOK_TOKEN, if it has one.")
    parser.add_argument("--remove", action="store_true", help="Remove the hooks.")
    parser.add_argument("--settings", default=str(Path.home() / ".claude" / "settings.json"))
    args = parser.parse_args(argv)

    if not args.remove and not args.host:
        parser.error("--host is required (or use --remove)")

    path = Path(args.settings)
    if path.exists():
        try:
            settings = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            print(f"{path} is not valid JSON. Nothing was changed.")
            return 1
        if not isinstance(settings, dict):
            print(f"{path} does not hold a JSON object. Nothing was changed.")
            return 1
        backup = path.with_name(path.name + BACKUP_SUFFIX)
        if not backup.exists():
            shutil.copy2(path, backup)
            print(f"Backup: {backup}")
    else:
        if args.remove:
            print("No settings file. Nothing to remove.")
            return 0
        path.parent.mkdir(parents=True, exist_ok=True)
        settings = {}

    if args.remove:
        count = remove_hooks(settings)
        print(f"Removed {count} hook(s).")
    else:
        url = hook_url(args.host, args.port)
        add_hooks(settings, url, args.machine, args.token)
        print(f"Hooks for {', '.join(EVENTS)} now send to {url} as machine '{args.machine}'.")

    path.write_text(json.dumps(settings, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    if not args.remove:
        if app_answers(args.host, args.port, args.token):
            print("The app answers. Start a new Claude Code session to see it in Reachy's status.")
        else:
            print(
                "The app did not answer. Check that it runs, that this machine is on the same network, "
                f"and that the firewall of {args.host} allows TCP port {args.port}."
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
