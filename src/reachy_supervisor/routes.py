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

    @app.post(HOOK_PATH)
    async def _hooks(request: Request) -> Response:
        # Always answer 200 with an empty body, so a hook can never block or
        # change a Claude Code session. Bad input is dropped.
        token = supervisor.settings.hook_token
        if token and not hmac.compare_digest(request.headers.get(TOKEN_HEADER, ""), token):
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
        token = supervisor.settings.hook_token
        host = request.client.host if request.client else ""
        local = host in {"127.0.0.1", "::1", "localhost"}
        if token and not local and not hmac.compare_digest(request.headers.get(TOKEN_HEADER, ""), token):
            return JSONResponse({"error": "token required"}, status_code=401)
        sessions = supervisor.store.sessions()
        return JSONResponse({"summary": supervisor.summary(), "sessions": [s.to_dict() for s in sessions]})
