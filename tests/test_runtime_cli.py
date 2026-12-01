import json
from pathlib import Path

import pytest

from reachy_supervisor import claude_cli
from reachy_supervisor.runtime import HELP_TEXT, Settings, Supervisor
from reachy_supervisor.speaker import SAY_PREFIX, say_request
from reachy_supervisor.telegram import TelegramChat


class FakeChat:
    def __init__(self):
        self.sent = []

    def send(self, text):
        self.sent.append(text)
        return True

    def start_polling(self, on_text, stop_event):
        pass


def make_supervisor(**settings):
    spoken = []
    chat = FakeChat()
    sup = Supervisor(Settings(**settings), say=lambda t: spoken.append(t) or True, chat=chat)
    return sup, spoken, chat


def test_settings_from_env_defaults_and_values():
    s = Settings.from_env({})
    assert s.permission_mode == "auto" and s.speak is True and s.min_turn_seconds == 120
    s = Settings.from_env({"SUPERVISOR_MIN_TURN_SECONDS": "bad", "SUPERVISOR_SPEAK": "0", "TELEGRAM_CHAT_ID": " 42 "})
    assert s.min_turn_seconds == 120 and s.speak is False and s.telegram_chat_id == "42"


def test_needs_you_is_spoken_and_sent_to_chat():
    sup, spoken, chat = make_supervisor()
    note = sup.handle_event(
        {
            "session_id": "s1",
            "hook_event_name": "Notification",
            "cwd": "/w/infra",
            "notification_type": "permission_prompt",
            "message": "Claude needs your permission to use Bash",
        }
    )
    line = sup.deliver(note)
    assert line == "infra needs you. Claude needs your permission to use Bash."
    assert spoken == [line] and chat.sent == [line]


def test_speak_off_sends_chat_only():
    sup, spoken, chat = make_supervisor(speak=False)
    note = sup.handle_event(
        {"session_id": "s", "hook_event_name": "Notification", "cwd": "/w/a", "notification_type": "permission_prompt"}
    )
    sup.deliver(note)
    assert spoken == [] and len(chat.sent) == 1


def test_chat_status_and_help():
    sup, _, chat = make_supervisor()
    sup.handle_chat_text("/status")
    sup.handle_chat_text("hello")
    assert chat.sent == ["No sessions are active.", HELP_TEXT]


def test_resolve_project_is_limited_to_the_root(tmp_path: Path):
    (tmp_path / "shop-api").mkdir()
    assert claude_cli.resolve_project(tmp_path, "Shop API").name == "shop-api"
    for bad in ("..", "../x", "a/b", "", "c:\\windows"):
        with pytest.raises(claude_cli.TaskError):
            claude_cli.resolve_project(tmp_path, bad)
    with pytest.raises(claude_cli.TaskError):
        claude_cli.resolve_project(tmp_path, "missing")


def test_build_argv_and_prompts(tmp_path: Path):
    req = claude_cli.TaskRequest(task="Add a refund endpoint!", project_dir=tmp_path, mode="swarm", model="fable")
    argv = claude_cli.build_argv(req)
    assert argv[:6] == ["claude", "--bg", "--name", "reachy-add-a-refund-endpoint", "--permission-mode", "auto"]
    assert argv[6:8] == ["--model", "fable"]
    assert "Use a workflow" in argv[-1] and "Add a refund endpoint!" in argv[-1] and "{task}" not in argv[-1]
    for mode in claude_cli.MODES:
        assert "do it" in claude_cli.build_prompt(mode, "do it")
    with pytest.raises(claude_cli.TaskError):
        claude_cli.build_prompt("other", "x")
    with pytest.raises(claude_cli.TaskError):
        claude_cli.build_prompt("single", "  ")
    with pytest.raises(claude_cli.TaskError):
        claude_cli.build_argv(claude_cli.TaskRequest(task="x", project_dir=tmp_path, permission_mode="yolo"))


def test_say_request_shape():
    body = json.loads(say_request(" hello "))
    assert body["method"] == "conversation.say" and body["params"]["text"] == SAY_PREFIX + "hello"


def test_say_retries_until_the_voice_session_is_back():
    from reachy_supervisor.speaker import say

    calls, waits = [], []

    def flaky(text, url, timeout):
        calls.append(text)
        if len(calls) == 1:
            raise OSError("down")
        return len(calls) == 3

    assert say("hello", sleep=waits.append, say_once=flaky) is True
    assert len(calls) == 3 and waits == [3.0, 3.0]
    assert say("hello", attempts=2, sleep=waits.append, say_once=lambda *a: False) is False
    assert say("  ") is False


def test_telegram_reads_only_the_configured_chat():
    chat = TelegramChat("token", "42")
    body = {
        "result": [
            {"update_id": 7, "message": {"chat": {"id": 42}, "text": " status "}},
            {"update_id": 8, "message": {"chat": {"id": 99}, "text": "status"}},
            {"update_id": 9, "message": {"chat": {"id": 42}}},
        ]
    }
    assert chat.texts_from_updates(body) == ["status"]
    assert chat._offset == 10
    assert TelegramChat("", "").send("x") is False
