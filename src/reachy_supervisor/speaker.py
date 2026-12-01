"""Make Reachy say a line through the conversation app's control interface.

The conversation app exposes JSON-RPC on a WebSocket at `/rpc`. Its
`conversation.say` method gives the text to the voice model as a turn, so the
model can change the words a little. `SAY_PREFIX` tells it not to.
"""

from __future__ import annotations
import json
import time
import logging
from typing import Callable


logger = logging.getLogger(__name__)

DEFAULT_RPC_URL = "ws://127.0.0.1:7860/rpc"
SAY_PREFIX = "Status update for the user. Say only these words, with no changes: "


def say_request(text: str, request_id: int = 1) -> str:
    """Return the JSON-RPC request that speaks *text*."""
    return json.dumps(
        {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": "conversation.say",
            "params": {"text": SAY_PREFIX + text.strip()},
        }
    )


def _say_once(text: str, url: str, timeout: float) -> bool:
    from websockets.sync.client import connect

    with connect(url, open_timeout=timeout, close_timeout=2.0) as socket:
        socket.send(say_request(text))
        while True:
            # The app also pushes event notifications on this socket. Skip them.
            reply = json.loads(socket.recv(timeout=timeout))
            if reply.get("id") == 1:
                break
    if "error" in reply:
        logger.info("The conversation app refused to speak: %s", reply["error"])
        return False
    return True


def say(
    text: str,
    *,
    url: str = DEFAULT_RPC_URL,
    timeout: float = 8.0,
    attempts: int = 4,
    retry_seconds: float = 3.0,
    sleep: Callable[[float], None] = time.sleep,
    say_once: Callable[[str, str, float], bool] = _say_once,
) -> bool:
    """Speak *text*. Return False if the app cannot speak. Never raises.

    The voice connection drops and reconnects from time to time, and the app
    answers "no active session" during that gap. So try a few times.
    """
    if not text.strip():
        return False
    for attempt in range(max(1, attempts)):
        if attempt:
            sleep(retry_seconds)
        try:
            if say_once(text, url, timeout):
                return True
        except Exception as exc:
            logger.info("Could not speak the status line: %s", type(exc).__name__)
    return False
