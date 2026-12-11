import io
import json

import pytest

from wishboard import env as env_mod
from wishboard import mcp_server


def run_lines(lines: list[str]) -> list[dict]:
    stdin = io.StringIO("\n".join(lines) + "\n")
    stdout = io.StringIO()
    mcp_server.serve(stdin, stdout)
    return [json.loads(line) for line in stdout.getvalue().strip().splitlines() if line.strip()]


def test_initialize_handshake() -> None:
    out = run_lines([json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})])
    assert out[0]["result"]["protocolVersion"] == mcp_server.PROTOCOL_VERSION
    assert out[0]["result"]["serverInfo"]["name"] == "wishboard"
    assert "tools" in out[0]["result"]["capabilities"]


def test_initialized_notification_is_silent() -> None:
    out = run_lines([json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"})])
    assert out == []


def test_tools_list_exposes_four_tools() -> None:
    out = run_lines([json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})])
    names = [t["name"] for t in out[0]["result"]["tools"]]
    assert names == ["wishboard_doctor", "wishboard_schematic", "wishboard_pcb", "wishboard_openapi"]
    for tool in out[0]["result"]["tools"]:
        assert tool["inputSchema"]["type"] == "object"


def test_unknown_tool_returns_error_content() -> None:
    out = run_lines([json.dumps({
        "jsonrpc": "2.0", "id": 3, "method": "tools/call",
        "params": {"name": "wishboard_nope", "arguments": {}},
    })])
    assert out[0]["result"]["isError"] is True
    assert "未知工具" in out[0]["result"]["content"][0]["text"]


def test_doctor_tool_text(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(env_mod, "detect", lambda: env_mod.EnvReport([
        env_mod.Probe("python", True, "3.13"),
        env_mod.Probe("嘉立创开放平台", False, "密钥未配置", "init"),
    ]))
    out = run_lines([json.dumps({
        "jsonrpc": "2.0", "id": 4, "method": "tools/call",
        "params": {"name": "wishboard_doctor", "arguments": {}},
    })])
    text = out[0]["result"]["content"][0]["text"]
    assert "python: OK" in text
    assert "可选" in text
    assert out[0]["result"]["isError"] is False


def test_tool_failure_is_reported_not_raised(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(_args: dict) -> str:
        raise RuntimeError("EDA 会话不见了")

    monkeypatch.setitem(mcp_server.HANDLERS, "wishboard_pcb", boom)
    out = run_lines([json.dumps({
        "jsonrpc": "2.0", "id": 5, "method": "tools/call",
        "params": {"name": "wishboard_pcb", "arguments": {"case": "c", "session": "s"}},
    })])
    assert out[0]["result"]["isError"] is True
    assert "EDA 会话不见了" in out[0]["result"]["content"][0]["text"]


def test_bad_json_and_unknown_method() -> None:
    out = run_lines(["{not json", json.dumps({"jsonrpc": "2.0", "id": 6, "method": "wat"})])
    assert out[0]["error"]["code"] == -32700
    assert out[1]["error"]["code"] == -32601
