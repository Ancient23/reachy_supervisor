from reachy_supervisor.store import IDLE, ENDED, WORKING, NEEDS_YOU, SessionStore, project_name
from reachy_supervisor.status import summary_line, announcement_line


def ev(name, sid="s1", cwd="C:\\Projects\\shop-api", **extra):
    return {"session_id": sid, "hook_event_name": name, "cwd": cwd, **extra}


def test_project_name_handles_both_separators():
    assert project_name("C:\\Projects\\shop-api\\") == "shop-api"
    assert project_name("/home/me/docs-site") == "docs-site"
    assert project_name("") == "unknown project"


def test_events_without_ids_are_ignored():
    store = SessionStore()
    assert store.apply_event({"hook_event_name": "Stop"}) is None
    assert store.apply_event({"session_id": "x"}) is None
    assert store.sessions() == []


def test_permission_prompt_announces_once():
    store = SessionStore()
    store.apply_event(ev("UserPromptSubmit"), machine="desk-pc", now=0)
    note = ev("Notification", notification_type="permission_prompt", message="Claude needs your permission to use Bash")
    first = store.apply_event(note, machine="desk-pc", now=5)
    assert first is not None and first.kind == "needs_you" and first.machine == "desk-pc"
    assert announcement_line(first) == "shop-api needs you. Claude needs your permission to use Bash."
    assert store.apply_event(note, now=6) is None
    assert store.get("s1").state == NEEDS_YOU


def test_idle_prompt_is_quiet():
    store = SessionStore()
    assert store.apply_event(ev("Notification", notification_type="idle_prompt", message="waiting"), now=1) is None
    assert store.get("s1").state == IDLE


def test_short_turn_is_silent_and_long_turn_is_announced():
    store = SessionStore(min_turn_seconds=120)
    store.apply_event(ev("UserPromptSubmit"), now=0)
    assert store.apply_event(ev("Stop"), now=30) is None
    store.apply_event(ev("UserPromptSubmit"), now=100)
    assert store.get("s1").state == WORKING
    done = store.apply_event(ev("Stop"), now=400)
    assert done is not None and announcement_line(done) == "shop-api: the task is complete."
    assert store.get("s1").state == IDLE


def test_session_started_by_reachy_is_always_announced():
    store = SessionStore(min_turn_seconds=120)
    store.expect_spawn("c:/projects/shop-api/", now=0)
    store.apply_event(ev("SessionStart", source="startup"), now=3)
    assert store.get("s1").started_by_reachy is True
    assert store.apply_event(ev("Stop"), now=10) is not None
    # A second session in the same folder is not claimed again.
    store.apply_event(ev("SessionStart", sid="s2"), now=12)
    assert store.get("s2").started_by_reachy is False


def test_spawn_claim_expires():
    store = SessionStore()
    store.expect_spawn("C:\\Projects\\shop-api", now=0)
    store.apply_event(ev("SessionStart"), now=500)
    assert store.get("s1").started_by_reachy is False


def test_ended_sessions_are_forgotten_later():
    store = SessionStore(forget_ended_seconds=600)
    store.apply_event(ev("SessionEnd", reason="logout"), now=0)
    assert store.get("s1").state == ENDED
    assert len(store.sessions(now=100)) == 1
    assert store.sessions(now=700) == []


def test_summary_lines():
    store = SessionStore()
    assert summary_line(store.sessions()) == "No sessions are active."
    store.apply_event(ev("UserPromptSubmit", sid="a", cwd="/w/webshop"), now=0)
    assert summary_line(store.sessions(now=1)) == "1 session is in progress: webshop."
    store.apply_event(ev("UserPromptSubmit", sid="b", cwd="/w/docs-site"), now=1)
    store.apply_event(
        ev("Notification", sid="c", cwd="/w/shop-api", notification_type="permission_prompt", message="x"), now=2
    )
    line = summary_line(store.sessions(now=3))
    assert line.startswith("shop-api needs you. 2 sessions are in progress: ")
    assert line.count(".") == 2


def test_long_detail_is_cut():
    store = SessionStore()
    note = store.apply_event(ev("Notification", notification_type="permission_prompt", message="word " * 100), now=0)
    assert len(announcement_line(note)) < 170
