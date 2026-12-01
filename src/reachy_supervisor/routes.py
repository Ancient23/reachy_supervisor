"""HTTP routes: the hook receiver and a JSON view of the sessions."""

from __future__ import annotations
import hmac
import logging
from typing import Any

import socket
from pathlib import Path

from fastapi import Body, FastAPI, Request, Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from .runtime import Supervisor
from .claude_cli import TaskError
from .config_store import ConfigError


logger = logging.getLogger(__name__)

DASHBOARD_DIR = Path(__file__).parent / "dashboard"


def lan_address() -> str:
    """Return this machine's address on the local network, for the install command."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("10.255.255.255", 1))  # no packet is sent
        return str(probe.getsockname()[0])
    except OSError:
        return "127.0.0.1"
    finally:
        probe.close()

HOOK_PATH = "/supervisor/hooks"
MACHINE_HEADER = "x-supervisor-machine"
TOKEN_HEADER = "x-supervisor-token"
MAX_BODY_BYTES = 256 * 1024


def mount_routes(app: FastAPI, supervisor: Supervisor) -> None:
    """Add the supervisor routes to the app's web server."""

    def _is_local(request: Request) -> bool:
        host = request.client.host if request.client else ""
        return host in {"127.0.0.1", "::1", "localhost"}

    def _has_token(request: Request) -> bool:
        token = supervisor.settings.hook_token
        return bool(token) and hmac.compare_digest(request.headers.get(TOKEN_HEADER, ""), token)

    def _allowed(request: Request) -> bool:
        """This machine is always allowed. Other machines need the token, and one must be set."""
        return _is_local(request) or _has_token(request)

    def _denied() -> JSONResponse:
        return JSONResponse({"error": "Enter the token on the Settings page to use the dashboard from another device."}, status_code=401)

    # -- dashboard pages ------------------------------------------------------

    @app.get("/supervisor")
    def _dashboard_redirect() -> RedirectResponse:
        return RedirectResponse("/supervisor/")

    @app.get("/supervisor/")
    def _dashboard() -> FileResponse:
        return FileResponse(DASHBOARD_DIR / "index.html", headers={"Cache-Control": "no-store"})

    app.mount("/supervisor/assets", StaticFiles(directory=str(DASHBOARD_DIR / "assets")), name="supervisor-assets")

    # -- dashboard data -------------------------------------------------------

    @app.get("/supervisor/api/state")
    def _api_state(request: Request) -> JSONResponse:
        if not _allowed(request):
            return _denied()
        return JSONResponse(supervisor.state_payload())

    @app.get("/supervisor/api/setup")
    def _api_setup(request: Request) -> JSONResponse:
        # The token itself is shown only to a browser on this machine.
        if not _allowed(request):
            return _denied()
        return JSONResponse(
            {
                "host": lan_address(),
                "port": request.url.port or 7860,
                "token": supervisor.settings.hook_token if _is_local(request) else "",
                "token_set": bool(supervisor.settings.hook_token),
            }
        )

    # -- editors: settings, persona, task prompts -----------------------------
    # Reading needs the same access as the rest of the dashboard. Changing is
    # allowed only from a browser on this machine, with or without a token,
    # because these values include the permission mode and the tokens.

    def _local_only() -> JSONResponse:
        return JSONResponse(
            {"ok": False, "message": "Change settings in a browser on the machine that runs the app."}, status_code=403
        )

    def _edit(request: Request, action: Any) -> JSONResponse:
        if not _is_local(request):
            return _local_only()
        try:
            action()
        except (ConfigError, TaskError) as exc:
            return JSONResponse({"ok": False, "message": str(exc)})
        except OSError as exc:
            return JSONResponse({"ok": False, "message": f"The file was not saved: {type(exc).__name__}."})
        return JSONResponse({"ok": True, "message": "Saved.", "config": supervisor.config_payload(local=True)})

    @app.get("/supervisor/api/config")
    def _api_config(request: Request) -> JSONResponse:
        if not _allowed(request):
            return _denied()
        return JSONResponse(supervisor.config_payload(local=_is_local(request)))

    @app.post("/supervisor/api/config/settings")
    def _api_settings(request: Request, body: dict[str, Any] = Body(...)) -> JSONResponse:
        return _edit(request, lambda: supervisor.save_settings(body))

    @app.post("/supervisor/api/config/persona")
    def _api_persona(request: Request, body: dict[str, Any] = Body(...)) -> JSONResponse:
        if body.get("restore"):
            return _edit(request, supervisor.restore_persona)
        tools = body.get("tools")
        return _edit(
            request,
            lambda: supervisor.save_persona(str(body.get("prompt") or ""), list(tools) if isinstance(tools, list) else []),
        )

    @app.post("/supervisor/api/config/prompt")
    def _api_prompt(request: Request, body: dict[str, Any] = Body(...)) -> JSONResponse:
        mode = str(body.get("mode") or "")
        if body.get("restore"):
            return _edit(request, lambda: supervisor.restore_prompt(mode))
        return _edit(request, lambda: supervisor.save_prompt(mode, str(body.get("text") or "")))

    @app.post("/supervisor/api/restart")
    def _api_restart(request: Request) -> JSONResponse:
        if not _is_local(request):
            return _local_only()
        supervisor.restart_app()
        return JSONResponse({"ok": True, "message": "The app restarts now. Reachy greets you when it is ready."})

    @app.post("/supervisor/api/task")
    def _api_task(request: Request, body: dict[str, Any] = Body(...)) -> JSONResponse:
        if not _allowed(request):
            return _denied()
        try:
            supervisor.start_task(
                str(body.get("task") or ""), str(body.get("project") or ""), str(body.get("mode") or "single")
            )
        except TaskError as exc:
            return JSONResponse({"ok": False, "message": str(exc)})
        return JSONResponse({"ok": True, "message": "The task is in progress."})

    @app.post("/supervisor/api/message")
    def _api_message(request: Request, body: dict[str, Any] = Body(...)) -> JSONResponse:
        if not _allowed(request):
            return _denied()
        how = str(body.get("how") or "auto")
        if how not in {"auto", "continue", "note"}:
            how = "auto"
        try:
            message = supervisor.message_session(str(body.get("session_id") or ""), str(body.get("message") or ""), how)
        except TaskError as exc:
            return JSONResponse({"ok": False, "message": str(exc)})
        return JSONResponse({"ok": True, "message": message})

    @app.post("/supervisor/relay/poll")
    async def _relay_poll(request: Request) -> JSONResponse:
        # A relay can make its machine deliver notes, so it always needs the token.
        if not _has_token(request):
            return JSONResponse({"error": "token required"}, status_code=401)
        try:
            body: Any = await request.json()
        except Exception:
            return JSONResponse({"error": "bad request"}, status_code=400)
        machine = str((body or {}).get("machine") or "").strip()[:60] if isinstance(body, dict) else ""
        if not machine:
            return JSONResponse({"error": "machine required"}, status_code=400)
        if "sessions" in body:
            supervisor.relays.update(machine, body.get("sessions"))
        work_dir = str(body.get("work_dir") or "").strip()
        if work_dir:
            supervisor.store.ignore_cwd(work_dir)
        for result in body.get("results") or []:
            if isinstance(result, dict) and result.get("id"):
                supervisor.relays.set_result(str(result["id"]), bool(result.get("ok")), str(result.get("error") or ""))
        return JSONResponse({"notes": supervisor.relays.take(machine)})

    @app.post(HOOK_PATH)
    async def _hooks(request: Request) -> Response:
        # Always answer 200 with an empty body, so a hook can never block or
        # change a Claude Code session. Bad input is dropped.
        # Hooks on this machine need no token. Other machines need it when one is set.
        if supervisor.settings.hook_token and not _is_local(request) and not _has_token(request):
            return Response(status_code=200)
        raw = await request.body()
        if len(raw) > MAX_BODY_BYTES:
            return Response(status_code=200)
        try:
            event: Any = await request.json()
        except Exception:
            return Response(status_code=200)
        if isinstance(event, dict):
            host = supervisor.local_machine if _is_local(request) else (request.client.host if request.client else "")
            machine = (request.headers.get(MACHINE_HEADER) or host or "unknown").strip()[:60]
            try:
                supervisor.handle_event(event, machine=machine)
            except Exception:
                logger.exception("Could not apply a hook event")
        return Response(status_code=200)

    @app.get("/supervisor/sessions")
    def _sessions(request: Request) -> JSONResponse:
        # Session reports can hold private detail. When a token is set, other machines must send it.
        if supervisor.settings.hook_token and not _is_local(request) and not _has_token(request):
            return JSONResponse({"error": "token required"}, status_code=401)
        sessions = supervisor.store.sessions()
        return JSONResponse({"summary": supervisor.summary(), "sessions": [s.to_dict() for s in sessions]})
