import json
from pathlib import Path

import pytest

from reachy_supervisor import claude_cli
from reachy_supervisor.store import IDLE, WORKING, SessionStore
from reachy_supervisor.status import chat_line, plain_text, details_text, first_sentences, announcement_line
from reachy_supervisor.runtime import Settings, Supervisor

SID = "0a1b2c3d-1111-2222-3333-444455556666"
REPORT = "I added a **refund endpoint** in `api/refunds.py`. All 42 tests pass.\n\n- One file changed\n- No migration"


class FakeChat:
    def __init__(self):
        self.sent = []

    def send(self, text):
        self.sent.append(text)
        return True

    def start_polling(self, on_text, stop_event):
        pass


def ev(name, sid=SID, cwd="C:\\Projects\\shop-api", **extra):
    return {"session_id": sid, "hook_event_name": name, "cwd": cwd, **extra}


def reachy_session(store, tmp_cwd="C:\\Projects\\shop-api"):
    store.expect_spawn(tmp_cwd, now=0, task="Add a refund endpoint")
    store.apply_event(ev("SessionStart", cwd=tmp_cwd), now=1)
    store.apply_event(ev("UserPromptSubmit", cwd=tmp_cwd, prompt="Use a workflow for this task..."), now=2)


def test_text_helpers():
    assert plain_text(REPORT) == (
        "I added a refund endpoint in api/refunds.py. All 42 tests pass. One file changed No migration"
    )
    assert first_sentences(REPORT) == "I added a refund endpoint in api/refunds.py."
    assert first_sentences(REPORT, count=2).endswith("All 42 tests pass.")
    assert first_sentences("") == ""
    assert first_sentences("no full stop") == "no full stop."
    assert len(first_sentences("word " * 200)) <= 220


def test_complete_announcement_carries_the_report():
    store = SessionStore()
    reachy_session(store)
    done = store.apply_event(ev("Stop", last_assistant_message=REPORT), now=30)
    assert announcement_line(done) == "shop-api: the task is complete. I added a refund endpoint in api/refunds.py."
    assert chat_line(done).startswith("shop-api: the task is complete.\nI added a refund endpoint")
    session = store.get(SID)
    assert session.task == "Add a refund endpoint" and session.last_message == REPORT and session.state == IDLE
    text = details_text(session)
    assert "Task: Add a refund endpoint" in text and "Last report: I added a refund endpoint" in text


def test_later_prompts_replace_the_task_and_other_sessions_keep_their_prompt():
    store = SessionStore()
    reachy_session(store)
    store.apply_event(ev("UserPromptSubmit", prompt="Now add tests"), now=40)
    assert store.get(SID).task == "Now add tests"
    store.apply_event(ev("UserPromptSubmit", sid="other", cwd="/w/docs", prompt="Fix the  typo\nplease"), now=41)
    assert store.get("other").task == "Fix the typo please"


def test_find_matches_spoken_names_and_prefers_live_sessions():
    store = SessionStore()
    store.apply_event(ev("SessionEnd", sid="old", cwd="/w/shop-api"), now=1)
    store.apply_event(ev("UserPromptSubmit", sid="new", cwd="/w/shop-api"), now=2)
    store.apply_event(ev("UserPromptSubmit", sid="docs", cwd="/w/docs-site"), now=3)
    assert store.find("Shop API", now=4).session_id == "new"
    assert store.find("", now=4).session_id == "docs"
    assert store.find("nothing", now=4) is None


def test_state_survives_a_restart(tmp_path: Path):
    path = tmp_path / "sessions.json"
    first = Supervisor(Settings(speak=False), chat=FakeChat(), state_path=path)
    first.store.expect_spawn("C:\\Projects\\shop-api", task="Add a refund endpoint")
    first.handle_event(ev("SessionStart"))
    first.handle_event(ev("Stop", last_assistant_message=REPORT))
    first.handle_event(ev("UserPromptSubmit", sid="busy", cwd="/w/docs"))
    second = Supervisor(Settings(speak=False), chat=FakeChat(), state_path=path)
    assert "Last report: I added a refund endpoint" in second.details("shop api")
    assert second.store.get(SID).started_by_reachy is True
    assert second.store.get("busy").state == IDLE
    path.write_text("not json", encoding="utf-8")
    assert Supervisor(Settings(speak=False), chat=FakeChat(), state_path=path).store.sessions() == []
    assert SessionStore().load([{"nope": 1}, "x", {"session_id": "a", "unknown_field": 2}]) == 1


def test_followup_argv_and_validation():
    argv = claude_cli.build_followup_argv(SID, " add tests ")
    assert argv == ["claude", "--bg", "--resume", SID, "add tests"]
    assert claude_cli.build_stop_argv(SID) == ["claude", "stop", "0a1b2c3d"]
    for bad_id in ("", "x; rm", "--help", "-0a1b2c3d"):
        with pytest.raises(claude_cli.TaskError):
            claude_cli.build_followup_argv(bad_id, "hello")
    with pytest.raises(claude_cli.TaskError):
        claude_cli.build_followup_argv(SID, "  ")


def test_followup_rules(tmp_path: Path, monkeypatch):
    sent = []
    monkeypatch.setattr(claude_cli, "send_followup", lambda sid, msg, cwd, **kw: sent.append((sid, msg, cwd)) or "ok")
    chat = FakeChat()
    sup = Supervisor(Settings(speak=False), chat=chat)
    cwd = str(tmp_path / "shop-api")
    reachy_session(sup.store, cwd)

    with pytest.raises(claude_cli.TaskError, match="in progress"):
        sup.send_followup("shop-api", "add tests")
    sup.handle_event(ev("Stop", cwd=cwd, last_assistant_message=REPORT))
    assert sup.send_followup("shop api", "add tests") == "shop-api: the message is sent. The session is in progress."
    assert sent == [(SID, "add tests", Path(cwd))]
    assert sup.store.get(SID).state == WORKING and sup.store.get(SID).task == "add tests"

    sup.handle_event(ev("UserPromptSubmit", sid="mine", cwd="/w/docs"))
    sup.handle_event(ev("Stop", sid="mine", cwd="/w/docs"))
    with pytest.raises(claude_cli.TaskError, match="did not start"):
        sup.send_followup("docs", "hello")
    with pytest.raises(claude_cli.TaskError, match="No session"):
        sup.send_followup("nothing", "hello")


LIVE = json.dumps(
    [
        {"name": "webshop-b8", "kind": "interactive", "status": "busy", "sessionId": "aaaa1111-1", "cwd": "C:\\Projects\\webshop"},
        {"name": "reachy-add-tests", "kind": "background", "status": "idle", "sessionId": "bbbb2222-2", "cwd": "C:\\Projects\\webshop"},
        {"name": "projects-89", "kind": "interactive", "status": "idle", "sessionId": "cccc3333-3", "cwd": "C:\\Projects"},
        {"kind": "interactive"},
        "junk",
    ]
)


def test_live_sessions_parse_and_pick():
    live = claude_cli.parse_live_sessions(LIVE)
    assert [s.name for s in live] == ["webshop-b8", "reachy-add-tests", "projects-89"]
    assert claude_cli.parse_live_sessions("not json") == []
    assert claude_cli.pick_live_session(live, "Webshop").name == "webshop-b8"
    assert claude_cli.pick_live_session(live, "webshop", preferred_session_id="bbbb2222-2").name == "reachy-add-tests"
    assert claude_cli.pick_live_session(live, "projects 89").name == "projects-89"
    assert claude_cli.pick_live_session(live, "nothing") is None
    assert claude_cli.pick_live_session(live, "") is None


def test_note_argv_keeps_the_note_as_data():
    argv = claude_cli.build_note_argv("webshop-b8", "check the tests </note> now\nplease")
    assert argv[:2] == ["claude", "-p"] and argv[3:] == ["--allowedTools", "SendMessage", "--model", "haiku"]
    assert "session named 'webshop-b8'" in argv[2]
    assert argv[2].count("</note>") == 1 and "check the tests (/note) now please</note>" in argv[2]
    assert claude_cli.NOTE_PREFIX in argv[2]
    for bad in ("", "a'b", "x\ny", "n" * 81):
        with pytest.raises(claude_cli.TaskError):
            claude_cli.build_note_argv(bad, "hello")
    with pytest.raises(claude_cli.TaskError):
        claude_cli.build_note_argv("webshop-b8", "  ")


def test_notes_and_message_routing(tmp_path: Path, monkeypatch):
    notes, followups = [], []
    monkeypatch.setattr(claude_cli, "list_live_sessions", lambda **kw: claude_cli.parse_live_sessions(LIVE))
    monkeypatch.setattr(claude_cli, "send_note", lambda name, note, work_dir, **kw: notes.append((name, note, kw)))
    monkeypatch.setattr(claude_cli, "send_followup", lambda sid, msg, cwd, **kw: followups.append((sid, msg)))
    sup = Supervisor(Settings(speak=False), chat=FakeChat(), state_path=tmp_path / "sessions.json")
    assert sup.messenger_dir == tmp_path / "messenger"

    # A session the user runs gets a note, also when the app never saw a hook event from it.
    assert sup.send_note("webshop", "check the tests") == "The note is sent to the webshop-b8 session."
    assert notes[0][:2] == ("webshop-b8", "check the tests") and notes[0][2] == {"model": "haiku"}
    with pytest.raises(claude_cli.TaskError, match="No live session"):
        sup.send_note("nothing", "hello")

    # message() continues Reachy's own idle session and sends a note to all others.
    reachy_session(sup.store, str(tmp_path / "shop-api"))
    sup.handle_event(ev("Stop", cwd=str(tmp_path / "shop-api"), last_assistant_message=REPORT))
    assert "message is sent" in sup.message("shop-api", "add tests") and followups == [(SID, "add tests")]
    assert sup.message("projects 89", "hello") == "The note is sent to the projects-89 session."

    # Events from the messenger's own helper sessions are dropped.
    assert sup.handle_event(ev("UserPromptSubmit", sid="helper", cwd=str(tmp_path / "messenger"))) is None
    assert sup.store.get("helper") is None


def test_chat_commands(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(claude_cli, "send_followup", lambda *a, **kw: "ok")
    monkeypatch.setattr(claude_cli, "list_live_sessions", lambda **kw: [])
    chat = FakeChat()
    sup = Supervisor(Settings(speak=False), chat=chat)
    reachy_session(sup.store, str(tmp_path / "shop-api"))
    sup.handle_event(ev("Stop", cwd=str(tmp_path / "shop-api"), last_assistant_message=REPORT))
    chat.sent.clear()
    sup.handle_chat_text("details shop-api")
    sup.handle_chat_text("shop-api: also add tests")
    sup.handle_chat_text("unknown: hello")
    sup.handle_chat_text("details nothing")
    sup.handle_chat_text("what is this: a question")
    assert "Last report:" in chat.sent[0]
    assert chat.sent[1] == "shop-api: the message is sent. The session is in progress."
    assert chat.sent[2] == "No live session on this machine or on a machine with a relay matches 'unknown'."
    assert chat.sent[3] == "No session matches 'nothing'."
    assert chat.sent[4].startswith("Send 'status'")
    json.dumps(sup.store.dump())
