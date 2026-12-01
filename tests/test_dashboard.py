import json
from pathlib import Path

import pytest

from reachy_supervisor import claude_cli
from reachy_supervisor.store import MAX_EVENTS, SessionStore
from reachy_supervisor.runtime import Settings, Supervisor

SID = "0a1b2c3d-1111-2222-3333-444455556666"


class FakeChat:
    enabled = False

    def send(self, text):
        return True

    def start_polling(self, on_text, stop_event):
        pass


def ev(name, sid=SID, cwd="C:\\Projects\\shop-api", **extra):
    return {"session_id": sid, "hook_event_name": name, "cwd": cwd, **extra}


def test_sessions_keep_a_short_event_history():
    store = SessionStore()
    store.expect_spawn("C:\\Projects\\shop-api", now=0, task="Add a refund endpoint")
    store.apply_event(ev("SessionStart", source="startup"), machine="desk-pc", now=1)
    store.apply_event(ev("UserPromptSubmit", prompt="template text"), machine="desk-pc", now=2)
    note = ev("Notification", notification_type="permission_prompt", message="Claude needs your permission to use Bash")
    store.apply_event(note, machine="desk-pc", now=3)
    store.apply_event(note, machine="desk-pc", now=4)
    store.apply_event(ev("Stop", last_assistant_message="Done."), machine="desk-pc", now=5)
    store.apply_event(ev("SessionEnd", reason="other"), machine="desk-pc", now=6)
    session = store.get(SID)
    assert [e["name"] for e in session.events] == ["Reachy", "SessionStart", "UserPromptSubmit", "Notification", "Stop", "SessionEnd"]
    assert session.events[0]["text"] == "Reachy started the task: Add a refund endpoint"
    assert session.events[2]["text"] == "Work started: Add a refund endpoint"
    assert session.started_at == 1 and store.machines() == {"desk-pc": 6}

    for i in range(MAX_EVENTS + 20):
        store.apply_event(ev("UserPromptSubmit", prompt=f"p{i}"), machine="desk-pc", now=10 + i)
    assert len(store.get(SID).events) == MAX_EVENTS
    store.note_event(SID, "Note", "Reachy sent a note: hello", now=999)
    assert store.get(SID).events[-1] == {"t": 999, "name": "Note", "text": "Reachy sent a note: hello"}


def test_state_payload_and_restart(tmp_path: Path, monkeypatch):
    (tmp_path / "projects" / "shop-api").mkdir(parents=True)
    path = tmp_path / "data" / "sessions.json"
    path.parent.mkdir()
    sup = Supervisor(Settings(speak=False, projects_root=tmp_path / "projects"), chat=FakeChat(), state_path=path)
    sup.local_machine = "desk-pc"
    sup.handle_event(ev("UserPromptSubmit", prompt="Fix the bug"), machine="127.0.0.1")
    sup.handle_event(ev("UserPromptSubmit", sid="remote", cwd="/home/me/webshop", prompt="x"), machine="laptop")
    sup.relays.update("laptop", [{"name": "webshop-c1", "session_id": "remote"}])
    note = sup.handle_event(ev("Notification", notification_type="permission_prompt", message="Needs Bash"), machine="127.0.0.1")
    sup.deliver(note)

    state = sup.state_payload()
    json.dumps(state)
    assert state["projects"] == ["shop-api"]
    assert state["feed"][0]["text"] == "shop-api needs you. Needs Bash."
    by_id = {s["session_id"]: s for s in state["sessions"]}
    assert by_id[SID]["machine"] == "desk-pc" and by_id[SID]["is_local"] is True
    assert by_id["remote"]["machine"] == "laptop" and by_id["remote"]["is_local"] is False
    machines = {m["name"]: m for m in state["machines"]}
    assert list(machines) == ["desk-pc", "laptop"]
    assert machines["desk-pc"]["can"] == ["watch", "start tasks", "continue sessions", "send notes"]
    assert machines["laptop"]["relay"] is True and machines["laptop"]["can"] == ["watch", "send notes"]
    assert machines["laptop"]["last_event_at"] and state["settings"]["token_set"] is False

    again = Supervisor(Settings(speak=False), chat=FakeChat(), state_path=path)
    again.local_machine = "desk-pc"
    restored = again.state_payload()
    assert restored["feed"][0]["text"] == "shop-api needs you. Needs Bash."
    assert {m["name"] for m in restored["machines"]} == {"desk-pc", "laptop"}
    assert len(restored["sessions"]) == 2


def test_message_session_picks_the_route(tmp_path: Path, monkeypatch):
    notes, followups = [], []
    live = [claude_cli.LiveSession("webshop-a1", "mine", "C:\\Projects\\webshop", "interactive", "idle")]
    monkeypatch.setattr(claude_cli, "list_live_sessions", lambda **kw: live)
    monkeypatch.setattr(claude_cli, "send_note", lambda name, note, work_dir, **kw: notes.append((name, note)))
    monkeypatch.setattr(claude_cli, "send_followup", lambda sid, msg, cwd, **kw: followups.append((sid, msg)))
    sup = Supervisor(Settings(speak=False), chat=FakeChat())
    sup.local_machine = "desk-pc"
    cwd = str(tmp_path / "shop-api")
    sup.store.expect_spawn(cwd, task="Add a refund endpoint")
    sup.handle_event(ev("SessionStart", cwd=cwd), machine="desk-pc")
    sup.handle_event(ev("Stop", cwd=cwd, last_assistant_message="Done."), machine="desk-pc")
    sup.handle_event(ev("UserPromptSubmit", sid="mine", cwd="C:\\Projects\\webshop", prompt="x"), machine="desk-pc")

    assert "message is sent" in sup.message_session(SID, "add tests")
    assert followups == [(SID, "add tests")]
    assert sup.message_session("mine", "check the tests") == "The note is sent to the webshop-a1 session."
    assert notes == [("webshop-a1", "check the tests")]
    assert sup.store.get("mine").events[-1]["name"] == "Note"
    assert [f["kind"] for f in sup.state_payload()["feed"][:2]] == ["note", "message"]
    with pytest.raises(claude_cli.TaskError, match="not known"):
        sup.message_session("nope", "hello")
    with pytest.raises(claude_cli.TaskError, match="did not start"):
        sup.message_session("mine", "hello", how="continue")


def test_dashboard_routes(tmp_path: Path, monkeypatch):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from reachy_supervisor import routes

    started = []
    monkeypatch.setattr(claude_cli, "start_task", lambda request, **kw: started.append(request.task) or "ok")
    (tmp_path / "shop-api").mkdir()
    sup = Supervisor(Settings(speak=False, hook_token="s3cret", projects_root=tmp_path), chat=FakeChat())
    app = FastAPI()
    routes.mount_routes(app, sup)
    http = TestClient(app)  # not a local client, so it needs the token
    good = {"X-Supervisor-Token": "s3cret"}

    page = http.get("/supervisor/")
    assert page.status_code == 200 and "assets/app.js" in page.text
    for asset in ("app.js", "map.js", "style.css", "vendor/vue.global.prod.js", "vendor/three.module.min.js"):
        assert http.get(f"/supervisor/assets/{asset}").status_code == 200

    assert http.get("/supervisor/api/state").status_code == 401
    assert http.post("/supervisor/api/task", json={"task": "x", "project": "shop-api"}).status_code == 401
    assert http.post("/supervisor/api/message", json={"session_id": "a", "message": "x"}).status_code == 401
    assert started == []

    state = http.get("/supervisor/api/state", headers=good).json()
    assert state["projects"] == ["shop-api"] and state["settings"]["token_set"] is True
    setup = http.get("/supervisor/api/setup", headers=good).json()
    assert setup["token"] == "" and setup["token_set"] is True and setup["host"]

    ok = http.post("/supervisor/api/task", json={"task": "Add tests", "project": "shop-api", "mode": "plan"}, headers=good).json()
    assert ok == {"ok": True, "message": "The task is in progress."} and started == ["Add tests"]
    bad = http.post("/supervisor/api/task", json={"task": "x", "project": "../etc"}, headers=good).json()
    assert bad["ok"] is False and "not a valid project name" in bad["message"]
    missing = http.post("/supervisor/api/message", json={"session_id": "nope", "message": "x"}, headers=good).json()
    assert missing == {"ok": False, "message": "That session is not known."}

    # With no token set, a browser on another device cannot use the dashboard data at all.
    open_app = FastAPI()
    routes.mount_routes(open_app, Supervisor(Settings(speak=False), chat=FakeChat()))
    assert TestClient(open_app).get("/supervisor/api/state").status_code == 401
