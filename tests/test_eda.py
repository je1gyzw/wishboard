import json
import subprocess

from wishboard import eda
from wishboard import session as sess_mod


def test_run_invoke_uses_inline_code_for_small_snippet(monkeypatch):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({"ok": True, "value": {"x": 1}}), stderr="")

    monkeypatch.setattr(eda, "find_cli", lambda: "lceda-pro")
    monkeypatch.setattr(eda.subprocess, "run", fake_run)
    out = eda.run_invoke("sid", "return 1;", timeout_ms=1000)
    assert out == {"x": 1}
    cmd, kwargs = calls[0]
    assert "--code" in cmd and "--code-file" not in cmd
    assert "input" not in kwargs


def test_run_invoke_uses_stdin_for_large_snippet(monkeypatch):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({"ok": True, "value": {}}), stderr="")

    monkeypatch.setattr(eda, "find_cli", lambda: "lceda-pro")
    monkeypatch.setattr(eda.subprocess, "run", fake_run)
    code = "x" * 30000
    eda.run_invoke("sid", code, timeout_ms=1000)
    cmd, kwargs = calls[0]
    assert "--code-file" in cmd and "-" in cmd
    assert kwargs["input"] == code


def test_open_project_reuses_matching_session(monkeypatch, tmp_path):
    project = tmp_path / "proj.eprj3"
    project.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(sess_mod, "list_sessions", lambda: [
        sess_mod.Session(session_id="s1", origin="cli", status="alive", path=str(project), headless=False),
    ])
    res = sess_mod.open_project(project)
    assert res["reused"] is True and res["sessionId"] == "s1"


def test_open_project_calls_cli_when_no_session(monkeypatch, tmp_path):
    project = tmp_path / "proj.eprj3"
    project.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(sess_mod, "list_sessions", lambda: [])
    seen = []

    def fake_run(cmd, **kwargs):
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({"ok": True, "value": {"sessionId": "new-1", "path": str(project), "headless": True}}), stderr="")

    monkeypatch.setattr(sess_mod, "_find_cli", lambda: "lceda-pro")
    monkeypatch.setattr(sess_mod.subprocess, "run", fake_run)
    res = sess_mod.open_project(project, headless=True)
    assert res["sessionId"] == "new-1" and res["reused"] is False and res["headless"] is True
    assert "--headless" in seen[0]


def test_stop_service_parses_envelope(monkeypatch):
    monkeypatch.setattr(sess_mod, "_find_cli", lambda: "lceda-pro")
    monkeypatch.setattr(sess_mod.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({"ok": True, "value": "stopping"}), stderr=""))
    res = sess_mod.stop_service()
    assert res["ok"] is True and res["value"] == "stopping"
