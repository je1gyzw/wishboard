import json
from pathlib import Path

import pytest

from wishboard import env as env_mod
from wishboard import openapi as jlc


def test_no_credentials_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in jlc.ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(jlc, "CONFIG_PATHS", (Path("/nonexistent/a.json"),))
    assert jlc.credentials_present() is False


def test_credentials_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(jlc, "CONFIG_PATHS", (Path("/nonexistent/a.json"),))
    for key in jlc.ENV_KEYS:
        monkeypatch.setenv(key, "x")
    assert jlc.credentials_present() is True


def test_call_without_credentials_has_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(jlc, "CONFIG_PATHS", (Path("/nonexistent/a.json"),))
    for key in jlc.ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(jlc.OpenApiError) as excinfo:
        jlc.call("/lcsc/openapi/bom/search", {"querys": []})
    assert excinfo.value.code == "NO_CREDENTIALS"
    assert "jlc-openapi-cli init" in excinfo.value.hint


def test_list_endpoints_parses(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = {"version": "0.2.0", "total": 1, "endpoints": [{"path": "/a", "title": "A", "fieldCount": 1}]}

    def fake_run(args: list[str], *, timeout: int = 60):
        return 0, json.dumps(payload)

    monkeypatch.setattr(jlc, "_run", fake_run)
    assert jlc.list_endpoints()[0]["path"] == "/a"


def test_call_writes_body_file_and_parses(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = {}

    def fake_run(args: list[str], *, timeout: int = 60):
        seen["args"] = args
        body_file = Path(args[2])
        seen["body"] = json.loads(body_file.read_text(encoding="utf-8"))
        return 0, '{"ok":true}'

    monkeypatch.setattr(jlc, "credentials_present", lambda: True)
    monkeypatch.setattr(jlc, "_run", fake_run)
    result = jlc.call("/lcsc/openapi/bom/search", {"querys": [1]})
    assert result == {"ok": True}
    assert seen["body"] == {"querys": [1]}
    assert seen["args"][0] == "/lcsc/openapi/bom/search"


def test_403_gets_permission_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(jlc, "credentials_present", lambda: True)
    monkeypatch.setattr(jlc, "_run", lambda args, timeout=60: (1, "HTTP 403 接口权限不足"))
    with pytest.raises(jlc.OpenApiError) as excinfo:
        jlc.call("/lcsc/openapi/product/get/price/by/code", {})
    assert "业务线" in excinfo.value.hint


def test_openapi_probe_is_optional_for_doctor(monkeypatch: pytest.MonkeyPatch) -> None:
    ref = env_mod.EnvReport([
        env_mod.Probe("python", True, "ok"),
        env_mod.Probe("嘉立创开放平台", False, "密钥未配置", "init"),
    ])
    assert ref.ok is True
