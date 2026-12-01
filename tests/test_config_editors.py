import os
from pathlib import Path

import pytest

from reachy_supervisor import claude_cli, config_store
from reachy_supervisor.runtime import Settings, Supervisor
from reachy_supervisor.config_store import ConfigError


class FakeChat:
    enabled = False
    stopped = False

    def send(self, text):
        return True

    def start_polling(self, on_text, stop_event):
        pass

    def stop(self):
        self.stopped = True


@pytest.fixture
def clean_env(monkeypatch):
    for key in config_store.SETTING_KEYS.values():
        monkeypatch.delenv(key, raising=False)


def test_validate_settings(tmp_path: Path):
    good = config_store.validate_settings(
        {
            "speak": False,
            "min_turn_seconds": "45",
            "projects_root": str(tmp_path),
            "permission_mode": "acceptEdits",
            "orchestrator_model": "fable",
            "messenger_model": "",
            "telegram_chat_id": "-100123",
            "telegram_token": "123456789:AAExampleExampleExampleExample",
        }
    )
    assert good["SUPERVISOR_SPEAK"] == "0" and good["SUPERVISOR_MIN_TURN_SECONDS"] == "45"
    assert good["SUPERVISOR_MESSENGER_MODEL"] == "haiku" and good["TELEGRAM_CHAT_ID"] == "-100123"
    made = config_store.validate_settings({"hook_token": "generate"})["SUPERVISOR_HOOK_TOKEN"]
    assert len(made) == 48 and made != config_store.validate_settings({"hook_token": "generate"})["SUPERVISOR_HOOK_TOKEN"]
    assert config_store.validate_settings({"hook_token": ""}) == {"SUPERVISOR_HOOK_TOKEN": ""}
    for bad in (
        {"permission_mode": "yolo"},
        {"min_turn_seconds": "soon"},
        {"min_turn_seconds": "-1"},
        {"projects_root": str(tmp_path / "missing")},
        {"orchestrator_model": "fable; rm -rf"},
        {"telegram_chat_id": "abc"},
        {"telegram_token": "short"},
        {"hook_token": "tooshort"},
        {"projects_root": "a\nSUPERVISOR_PERMISSION_MODE=bypassPermissions"},
        {"unknown": 1},
    ):
        with pytest.raises(ConfigError):
            config_store.validate_settings(bad)


def test_update_env_file_keeps_other_lines(tmp_path: Path):
    path = tmp_path / ".env"
    path.write_text("# my notes\nSUPERVISOR_SPEAK=1\nOTHER=keep me\n\nTELEGRAM_CHAT_ID=\n", encoding="utf-8")
    config_store.update_env_file(path, {"SUPERVISOR_SPEAK": "0", "TELEGRAM_CHAT_ID": "42", "SUPERVISOR_HOOK_TOKEN": "abc"})
    assert path.read_text(encoding="utf-8") == (
        "# my notes\nSUPERVISOR_SPEAK=0\nOTHER=keep me\n\nTELEGRAM_CHAT_ID=42\nSUPERVISOR_HOOK_TOKEN=abc\n"
    )
    config_store.update_env_file(tmp_path / "new" / ".env", {"A": "1"})
    assert (tmp_path / "new" / ".env").read_text(encoding="utf-8") == "A=1\n"


def test_save_settings_writes_the_file_and_applies_at_once(tmp_path: Path, clean_env):
    chat = FakeChat()
    sup = Supervisor(Settings(), chat=chat, state_path=tmp_path / "sessions.json")
    sup.save_settings({"speak": False, "min_turn_seconds": 30, "permission_mode": "plan", "projects_root": str(tmp_path)})
    assert sup.settings.speak is False and sup.settings.permission_mode == "plan"
    assert sup.store.min_turn_seconds == 30 and sup.settings.projects_root == tmp_path
    assert "SUPERVISOR_PERMISSION_MODE=plan" in (tmp_path / ".env").read_text(encoding="utf-8")
    assert sup.chat is chat and chat.stopped is False

    sup.save_settings({"telegram_chat_id": "42", "telegram_token": "123456789:AAExampleExampleExampleExample"})
    assert chat.stopped is True and sup.chat is not chat and sup.chat.enabled is True
    with pytest.raises(ConfigError):
        sup.save_settings({"permission_mode": "yolo"})
    assert sup.settings.permission_mode == "plan"
    with pytest.raises(ConfigError, match="no data folder"):
        Supervisor(Settings(), chat=FakeChat()).save_settings({"speak": True})
    assert os.environ["SUPERVISOR_PERMISSION_MODE"] == "plan"


def test_config_payload_hides_tokens_from_other_devices(tmp_path: Path):
    settings = Settings(hook_token="s3cret-token-value-1", telegram_token="t", telegram_chat_id="42")
    sup = Supervisor(settings, chat=FakeChat(), state_path=tmp_path / "sessions.json")
    here = sup.config_payload(local=True)
    there = sup.config_payload(local=False)
    assert here["editable"] is True and here["settings"]["hook_token"] == "s3cret-token-value-1"
    assert there["editable"] is False and there["settings"]["hook_token"] == "" and there["settings"]["telegram_chat_id"] == ""
    assert there["settings"]["hook_token_set"] is True and there["settings"]["telegram_token_set"] is True
    assert "telegram_token" not in here["settings"]
    assert set(here["prompts"]) == set(claude_cli.MODES) and here["persona"]["is_default"] is True


def test_persona_copy_follows_the_package_until_the_user_edits(tmp_path: Path, monkeypatch):
    profiles = tmp_path / "profiles"
    assert config_store.sync_default_profile(profiles) == profiles
    target = profiles / "supervisor" / "profile.md"
    assert target.read_text(encoding="utf-8") == config_store.packaged_profile_text()

    # The app is updated: an unedited copy follows the new packaged text.
    monkeypatch.setattr(config_store, "packaged_profile_text", lambda: "+++\nschema_version = 1\ndefault_tools = [\n  \"dance\",\n]\n+++\n\nNew default.\n")
    config_store.sync_default_profile(profiles)
    assert "New default." in target.read_text(encoding="utf-8")

    # The user edits it: the next update keeps the user's text.
    config_store.write_persona(profiles, "My own persona.", ["supervisor_status", "dance", "dance"])
    monkeypatch.setattr(config_store, "packaged_profile_text", lambda: "+++\nschema_version = 1\n+++\n\nNewer default.\n")
    config_store.sync_default_profile(profiles)
    persona = config_store.read_persona(profiles)
    assert persona["prompt"] == "My own persona." and persona["is_default"] is False
    assert [t["name"] for t in persona["tools"] if t["on"]] == ["supervisor_status", "dance"]

    config_store.restore_persona(profiles)
    assert config_store.read_persona(profiles)["prompt"] == "Newer default."
    assert config_store.read_persona(profiles)["is_default"] is True


def test_persona_file_round_trip_keeps_other_header_keys(tmp_path: Path):
    profiles = tmp_path / "profiles"
    (profiles / "supervisor").mkdir(parents=True)
    (profiles / "supervisor" / "profile.md").write_text(
        '+++\nschema_version = 1\nvoice = "Serena"\nhidden = false\ndefault_tools = [\n  "dance",\n  "my_own_tool",\n]\n+++\n\nOld text.\n',
        encoding="utf-8",
    )
    persona = config_store.read_persona(profiles)
    assert {"name": "my_own_tool", "on": True, "what": "A tool from the profile file."} in persona["tools"]
    config_store.write_persona(profiles, 'Say "hello".\n\n## More\nText', ["my_own_tool", "start_task"])
    header, prompt = config_store.split_profile((profiles / "supervisor" / "profile.md").read_text(encoding="utf-8"))
    assert header == {"schema_version": 1, "voice": "Serena", "hidden": False, "default_tools": ["my_own_tool", "start_task"]}
    assert prompt == 'Say "hello".\n\n## More\nText'
    for prompt_text, tools in (("", ["dance"]), ("ok", ["bad name"]), ("ok", ["x; y"]), ("x" * 30000, [])):
        with pytest.raises(ConfigError):
            config_store.write_persona(profiles, prompt_text, tools)


def test_task_prompts_can_be_changed_and_restored(tmp_path: Path):
    prompts = tmp_path / "prompts"
    assert config_store.read_prompts(prompts)["swarm"]["is_default"] is True
    with pytest.raises(ConfigError, match="must contain"):
        config_store.write_prompt(prompts, "swarm", "No mark here.")
    with pytest.raises(ConfigError):
        config_store.write_prompt(prompts, "other", "{task}")
    config_store.write_prompt(prompts, "swarm", "Do this with a team: {task}")
    assert config_store.read_prompts(prompts)["swarm"] == {"text": "Do this with a team: {task}", "is_default": False}
    assert claude_cli.build_prompt("swarm", "add tests", override_dir=prompts) == "Do this with a team: add tests"
    assert "add tests" in claude_cli.build_prompt("single", "add tests", override_dir=prompts)
    request = claude_cli.TaskRequest(task="add tests", project_dir=tmp_path, mode="swarm", prompts_override=prompts)
    assert claude_cli.build_argv(request)[-1] == "Do this with a team: add tests"
    # A broken file by hand is ignored, so a task still starts.
    (prompts / "plan.md").write_text("no mark", encoding="utf-8")
    assert "add tests" in claude_cli.build_prompt("plan", "add tests", override_dir=prompts)
    config_store.restore_prompt(prompts, "swarm")
    assert config_store.read_prompts(prompts)["swarm"]["is_default"] is True


def test_only_this_machine_can_change_settings(tmp_path: Path, clean_env, monkeypatch):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from reachy_supervisor import routes

    restarts = []
    token = "s3cret-token-value-1"
    sup = Supervisor(Settings(hook_token=token), chat=FakeChat(), state_path=tmp_path / "sessions.json")
    sup.restart_app = lambda: restarts.append(1)
    app = FastAPI()
    routes.mount_routes(app, sup)
    far = TestClient(app)  # another device
    near = TestClient(app, client=("127.0.0.1", 50000))  # a browser on this machine
    good = {"X-Supervisor-Token": token}

    assert far.get("/supervisor/api/config").status_code == 401
    assert far.get("/supervisor/api/config", headers=good).json()["editable"] is False
    for path, body in (
        ("/supervisor/api/config/settings", {"permission_mode": "bypassPermissions"}),
        ("/supervisor/api/config/persona", {"prompt": "x", "tools": []}),
        ("/supervisor/api/config/prompt", {"mode": "swarm", "text": "{task}"}),
        ("/supervisor/api/restart", {}),
    ):
        assert far.post(path, json=body, headers=good).status_code == 403
    assert sup.settings.permission_mode == "auto" and restarts == []

    assert near.get("/supervisor/api/config").json()["settings"]["hook_token"] == token
    saved = near.post("/supervisor/api/config/settings", json={"permission_mode": "plan", "speak": False}).json()
    assert saved["ok"] is True and saved["config"]["settings"]["permission_mode"] == "plan"
    assert sup.settings.speak is False
    bad = near.post("/supervisor/api/config/settings", json={"permission_mode": "yolo"}).json()
    assert bad["ok"] is False and "permission mode" in bad["message"]

    persona = near.post("/supervisor/api/config/persona", json={"prompt": "Be brief.", "tools": ["start_task"]}).json()
    assert persona["ok"] is True and persona["config"]["persona"]["prompt"] == "Be brief."
    assert near.post("/supervisor/api/config/persona", json={"restore": True}).json()["config"]["persona"]["is_default"] is True
    prompt = near.post("/supervisor/api/config/prompt", json={"mode": "plan", "text": "Plan: {task}"}).json()
    assert prompt["config"]["prompts"]["plan"] == {"text": "Plan: {task}", "is_default": False}
    assert near.post("/supervisor/api/config/prompt", json={"mode": "plan", "text": "no mark"}).json()["ok"] is False
    assert near.post("/supervisor/api/config/prompt", json={"mode": "plan", "restore": True}).json()["config"]["prompts"]["plan"]["is_default"] is True
    assert near.post("/supervisor/api/restart").json()["ok"] is True and restarts == [1]
