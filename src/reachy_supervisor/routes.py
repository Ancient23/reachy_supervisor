"""HTTP routes: the hook receiver and a JSON view of the sessions."""

from __future__ import annotations
import hmac
import logging
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from .runtime import Supervisor


logger = logging.getLogger(__name__)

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
            host = request.client.host if request.client else "local"
            machine = (request.headers.get(MACHINE_HEADER) or host or "local").strip()[:60]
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
