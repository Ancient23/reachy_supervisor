import json
import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).parent.parent / "hooks" / "install_hooks.py"
spec = importlib.util.spec_from_file_location("install_hooks", SCRIPT)
install_hooks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(install_hooks)


def run(tmp_path, *args):
    return install_hooks.main([*args, "--settings", str(tmp_path / "settings.json")])


def test_install_keeps_other_settings_and_is_repeatable(tmp_path, monkeypatch):
    monkeypatch.setattr(install_hooks, "app_answers", lambda *a, **kw: True)
    path = tmp_path / "settings.json"
    other = {"hooks": [{"type": "command", "command": "echo hi"}]}
    path.write_text(json.dumps({"model": "x", "hooks": {"Stop": [other]}}), encoding="utf-8")

    assert run(tmp_path, "--host", "192.168.1.20", "--machine", "laptop", "--token", "s3") == 0
    assert run(tmp_path, "--host", "192.168.1.21", "--machine", "laptop") == 0

    settings = json.loads(path.read_text(encoding="utf-8"))
    assert settings["model"] == "x"
    assert sorted(settings["hooks"]) == sorted(install_hooks.EVENTS)
    assert settings["hooks"]["Stop"][0] == other and len(settings["hooks"]["Stop"]) == 2
    hook = settings["hooks"]["Notification"][0]["hooks"][0]
    assert hook == {
        "type": "http",
        "url": "http://192.168.1.21:7860/supervisor/hooks",
        "timeout": 3,
        "headers": {"X-Supervisor-Machine": "laptop"},
    }
    backup = json.loads((tmp_path / "settings.json.bak-reachy-supervisor").read_text(encoding="utf-8"))
    assert backup == {"model": "x", "hooks": {"Stop": [other]}}


def test_remove_restores_the_other_hooks(tmp_path, monkeypatch):
    monkeypatch.setattr(install_hooks, "app_answers", lambda *a, **kw: False)
    path = tmp_path / "settings.json"
    other = {"hooks": [{"type": "command", "command": "echo hi"}]}
    path.write_text(json.dumps({"hooks": {"Stop": [other]}}), encoding="utf-8")
    run(tmp_path, "--host", "10.0.0.5")
    assert run(tmp_path, "--remove") == 0
    assert json.loads(path.read_text(encoding="utf-8")) == {"hooks": {"Stop": [other]}}


def test_new_file_and_bad_file(tmp_path, monkeypatch):
    monkeypatch.setattr(install_hooks, "app_answers", lambda *a, **kw: True)
    assert run(tmp_path, "--remove") == 0
    assert not (tmp_path / "settings.json").exists()
    assert run(tmp_path, "--host", "10.0.0.5", "--machine", "pc") == 0
    assert len(json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))["hooks"]) == 5
    (tmp_path / "settings.json").write_text("{broken", encoding="utf-8")
    assert run(tmp_path, "--host", "10.0.0.5") == 1
    assert (tmp_path / "settings.json").read_text(encoding="utf-8") == "{broken"
