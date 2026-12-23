import io
import json

import pytest

from wishboard import env as env_mod
from wishboard import mcp_server
from wishboard.ir import Component, Endpoint, IR, Net


def run_lines(lines: list[str]) -> list[dict]:
    stdin = io.StringIO("\n".join(lines) + "\n")
    stdout = io.StringIO()
    mcp_server.serve(stdin, stdout)
    return [json.loads(line) for line in stdout.getvalue().strip().splitlines() if line.strip()]


def call_tool(name: str, arguments: dict | None = None) -> dict:
    out = run_lines([json.dumps({
        "jsonrpc": "2.0", "id": 9, "method": "tools/call",
        "params": {"name": name, "arguments": arguments or {}},
    })])
    return out[0]["result"]


def test_initialize_handshake() -> None:
    out = run_lines([json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})])
    assert out[0]["result"]["protocolVersion"] == mcp_server.PROTOCOL_VERSION
    assert out[0]["result"]["serverInfo"]["name"] == "wishboard"
    assert "tools" in out[0]["result"]["capabilities"]


def test_initialized_notification_is_silent() -> None:
    out = run_lines([json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"})])
    assert out == []


def test_tools_list_exposes_full_tool_surface() -> None:
    out = run_lines([json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})])
    tools = out[0]["result"]["tools"]
    names = [t["name"] for t in tools]
    assert names == [
        "wishboard_doctor", "wishboard_schematic", "wishboard_pcb", "wishboard_openapi",
        "wishboard_run", "wishboard_verify", "wishboard_plan", "wishboard_map",
        "wishboard_group", "wishboard_place", "wishboard_repair", "wishboard_layout",
        "wishboard_revise", "wishboard_experience",
    ]
    assert set(names) == set(mcp_server.HANDLERS)
    for tool in tools:
        assert tool["inputSchema"]["type"] == "object"
        assert tool["inputSchema"]["additionalProperties"] is False
        assert tool["description"]


def test_unknown_tool_returns_error_content() -> None:
    out = run_lines([json.dumps({
        "jsonrpc": "2.0", "id": 3, "method": "tools/call",
        "params": {"name": "wishboard_nope", "arguments": {}},
    })])
    assert out[0]["result"]["isError"] is True
    assert "未知工具" in out[0]["result"]["content"][0]["text"]


def test_doctor_tool_text_and_structured_envelope(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(env_mod, "detect", lambda: env_mod.EnvReport([
        env_mod.Probe("python", True, "3.13"),
        env_mod.Probe("嘉立创开放平台", False, "密钥未配置", "init"),
    ]))
    result = call_tool("wishboard_doctor")
    text = result["content"][0]["text"]
    assert "python: OK" in text
    assert "可选" in text
    assert result["isError"] is False
    env = result["structuredContent"]
    assert env["ok"] is True
    assert env["tool"] == "wishboard_doctor"
    assert env["stage"] == "doctor"
    assert set(env) >= {"ok", "tool", "stage", "failures", "artifacts", "nextActions", "report"}


def test_tool_failure_is_reported_not_raised(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(_args: dict) -> str:
        raise RuntimeError("EDA 会话不见了")

    monkeypatch.setitem(mcp_server.HANDLERS, "wishboard_pcb", boom)
    result = call_tool("wishboard_pcb", {"case": "c", "session": "s"})
    assert result["isError"] is True
    assert "EDA 会话不见了" in result["content"][0]["text"]
    env = result["structuredContent"]
    assert env["ok"] is False
    assert env["failures"]
    assert env["nextActions"]


def test_pcb_tool_keeps_legacy_text_and_adds_envelope(monkeypatch: pytest.MonkeyPatch) -> None:
    from wishboard import pcb as pcb_mod

    report = {
        "case": "mini", "pass": True, "boardMm": [40.0, 30.0], "ratlines": 0, "drc": 0,
        "drcByType": {}, "files": {"Gerber.zip": {"saved": True}, "BOM.csv": {"saved": True}},
    }
    monkeypatch.setattr(pcb_mod, "run", lambda *a, **k: report)
    result = call_tool("wishboard_pcb", {"case": "cases/mini", "board": "40x30"})
    assert json.loads(result["content"][0]["text"])["boardMm"] == [40.0, 30.0]
    assert result["isError"] is False
    env = result["structuredContent"]
    assert env["ok"] is True and env["stage"] == "pcb"
    assert any(path.endswith("Gerber.zip") for path in env["artifacts"])
    assert env["failures"] == []


def test_verify_tool_pass_and_failure_envelopes(monkeypatch: pytest.MonkeyPatch) -> None:
    from wishboard import verify as verify_mod

    good = {
        "case": "mini", "pass": True, "summary": {"total": 7, "passed": 7, "failed": 0},
        "checks": [{"id": "ir", "ok": True, "detail": "ok"}], "failed": [], "nextActions": [],
        "reportPath": "cases/mini/out/verify-report.json",
    }
    monkeypatch.setattr(verify_mod, "verify_case", lambda c: good)
    ok_result = call_tool("wishboard_verify", {"case": "cases/mini"})
    assert ok_result["isError"] is False
    env = ok_result["structuredContent"]
    assert env["ok"] is True and env["stage"] == "verify"
    assert env["artifacts"] == ["cases/mini/out/verify-report.json"]
    assert env["failures"] == []

    bad = {
        "case": "mini", "pass": False, "summary": {"total": 7, "passed": 6, "failed": 1},
        "checks": [{"id": "pcb", "ok": False, "detail": "飞线 2、DRC 1"}],
        "failed": ["pcb"], "nextActions": ["修复 PCB"], "reportPath": "cases/mini/out/verify-report.json",
    }
    monkeypatch.setattr(verify_mod, "verify_case", lambda c: bad)
    bad_result = call_tool("wishboard_verify", {"case": "cases/mini"})
    assert bad_result["isError"] is True
    env2 = bad_result["structuredContent"]
    assert env2["ok"] is False
    assert any("pcb" in item for item in env2["failures"])
    assert env2["nextActions"] == ["修复 PCB"]


def test_run_tool_maps_arguments_and_reports_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    from wishboard import orchestrator

    captured: dict = {}

    def fake_run(case, **kwargs):
        captured.update({"case": case, **kwargs})
        return {
            "case": "mini", "pass": False, "failedStage": "pcb", "nextActions": ["增大板框后重试"],
            "reportPath": "cases/mini/out/run-report.json",
            "stages": [{"name": "pcb", "status": "error", "error": "DRC 2"}],
        }

    monkeypatch.setattr(orchestrator, "run_pipeline", fake_run)
    result = call_tool("wishboard_run", {
        "case": "cases/mini", "wish": "测试", "session": "s1", "board": "50x40",
        "from": "pcb", "to": "pcb", "retries": 1, "cols": 4, "autoFix": True,
    })
    assert result["isError"] is True
    env = result["structuredContent"]
    assert env["ok"] is False and env["stage"] == "run"
    assert any("pcb" in item for item in env["failures"])
    assert env["nextActions"] == ["增大板框后重试"]
    assert env["artifacts"] == ["cases/mini/out/run-report.json"]
    assert captured["case"] == "cases/mini"
    assert captured["wish"] == "测试"
    assert captured["session"] == "s1"
    assert captured["board_mm"] == (50.0, 40.0)
    assert captured["start"] == "pcb" and captured["end"] == "pcb"
    assert captured["retries"] == 1 and captured["cols"] == 4
    assert captured["dry_run"] is False
    assert captured["auto_fix"] is True


def test_plan_tool_envelope(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    from wishboard import llm, spec_agent

    class FakeClient:
        def __init__(self, model=None):
            self.model = model or "fake"

    monkeypatch.setattr(llm, "Client", FakeClient)
    monkeypatch.setattr(spec_agent, "plan", lambda wish, *, client=None, out_dir=None: {
        "wish": wish, "model": client.model, "title": "测试板", "missing": [],
        "acceptance": 1, "specRetries": 0, "irRetries": 0,
        "stats": {"components": 2, "nets": 2, "endpoints": 4},
    })
    out = tmp_path / "newcase"
    result = call_tool("wishboard_plan", {"wish": "做一个测试板", "out": str(out)})
    assert result["isError"] is False
    env = result["structuredContent"]
    assert env["ok"] is True and env["stage"] == "plan"
    assert env["artifacts"] == [str(out / "spec.json"), str(out / "ir.json")]
    assert env["report"]["title"] == "测试板"


def test_map_tool_envelope_and_unmatched_failures(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    from wishboard import mapping

    case = tmp_path / "mapcase"
    case.mkdir()
    ir = IR(
        project="mapcase", board_mm=(40.0, 30.0),
        components=[
            Component(ref="R1", part="RES", footprint="R0805"),
            Component(ref="R2", part="RES", footprint="R0805"),
        ],
        nets=[
            Net(name="VCC", kind="power", endpoints=[Endpoint(ref="R1", pin="1"), Endpoint(ref="R2", pin="1")]),
            Net(name="GND", kind="ground", endpoints=[Endpoint(ref="R1", pin="2"), Endpoint(ref="R2", pin="2")]),
        ],
    )
    ir.save(case / "ir.json")

    class FakeRes:
        def __init__(self, ref, device):
            self.ref, self.device = ref, device

        def as_dict(self):
            return {"ref": self.ref, "device": self.device}

    def fake_resolve(ir, *, session=None, limit=5):
        summary = {
            "parts": 1, "components": 2, "matched": 1,
            "unmatched": [{"ref": "R2", "part": "RES", "candidates": ["Res_0805"]}],
            "warnings": [], "pass": False,
        }
        return [FakeRes("R1", "Res_0805"), FakeRes("R2", None)], summary

    monkeypatch.setattr(mapping, "resolve", fake_resolve)
    result = call_tool("wishboard_map", {"case": str(case)})
    assert result["isError"] is True
    env = result["structuredContent"]
    assert env["ok"] is False and env["stage"] == "map"
    assert any("R2" in item for item in env["failures"])
    assert env["nextActions"]
    assert (case / "devices.json").exists()


def test_revise_tool_history_and_restore(monkeypatch: pytest.MonkeyPatch) -> None:
    from wishboard import revise as revise_mod

    monkeypatch.setattr(revise_mod, "chain_history", lambda c: {
        "case": c.name, "exists": True, "chainFile": str(c / "revisions" / "chain.json"),
        "current": "REV-01", "locked": {"refs": ["D1"], "nets": [], "pins": ["R1.2"], "board_mm": False},
        "entries": [{"seq": 1, "id": "REV-01", "base": "base"}], "pass": True,
    })
    hist = call_tool("wishboard_revise", {"case": "cases/mini", "history": True})
    assert hist["isError"] is False
    env = hist["structuredContent"]
    assert env["ok"] is True and env["stage"] == "revise"
    assert env["report"]["current"] == "REV-01"
    assert env["artifacts"]

    monkeypatch.setattr(revise_mod, "restore_revision", lambda c, target, write=False: {
        "case": c.name, "action": "restore", "target": target, "currentBefore": "REV-02",
        "snapshot": "revisions/REV-01-ir-after.json", "stats": {}, "locked": {},
        "written": write, "pass": True, "currentAfter": target if write else "REV-02",
        "chainFile": str(c / "revisions" / "chain.json"),
    })
    preview = call_tool("wishboard_revise", {"case": "cases/mini", "restore": "REV-01"})
    assert preview["isError"] is False
    env2 = preview["structuredContent"]
    assert env2["report"]["written"] is False
    assert env2["nextActions"]

    applied = call_tool("wishboard_revise", {"case": "cases/mini", "restore": "REV-01", "write": True})
    env3 = applied["structuredContent"]
    assert env3["report"]["written"] is True
    assert env3["nextActions"] == []


def test_experience_tool_envelope(monkeypatch: pytest.MonkeyPatch) -> None:
    from wishboard import experience

    monkeypatch.setattr(experience, "list_records", lambda limit=20, path=None: [
        {"case": "env-monitor", "page": "P1", "pass": True}
    ])
    result = call_tool("wishboard_experience", {"limit": 1})
    assert result["isError"] is False
    env = result["structuredContent"]
    assert env["ok"] is True and env["stage"] == "experience"
    assert env["report"]["records"][0]["case"] == "env-monitor"
    assert env["artifacts"]





def test_pcb_tool_passes_layout_rules_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    from wishboard import pcb as pcb_mod

    captured: dict = {}

    def fake_run(*args, **kwargs):
        captured.update(kwargs)
        return {"pass": True, "boardMm": [40.0, 30.0], "ratlines": 0, "drc": 0, "files": {}}

    monkeypatch.setattr(pcb_mod, "run", fake_run)
    result = call_tool("wishboard_pcb", {"case": "cases/mini", "layoutRules": False})
    assert result["isError"] is False
    assert captured.get("layout_rules") is False


def test_experience_tool_pcb_kind(monkeypatch: pytest.MonkeyPatch) -> None:
    from pathlib import Path

    from wishboard import experience

    seen: dict = {}
    store = Path("x") / "pcb.json"
    monkeypatch.setattr(experience, "default_pcb_path", lambda: store)
    monkeypatch.setattr(experience, "list_records", lambda limit=20, path=None: (
        seen.update({"limit": limit, "path": path}) or [{"case": "pcb-case", "pass": True}]
    ))
    result = call_tool("wishboard_experience", {"kind": "pcb", "limit": 2})
    assert result["isError"] is False
    env = result["structuredContent"]
    assert env["ok"] is True and env["report"]["kind"] == "pcb"
    assert seen == {"limit": 2, "path": store}
    assert env["artifacts"] and "pcb.json" in env["artifacts"][0]


def test_bad_json_and_unknown_method() -> None:
    out = run_lines(["{not json", json.dumps({"jsonrpc": "2.0", "id": 6, "method": "wat"})])
    assert out[0]["error"]["code"] == -32700
    assert out[1]["error"]["code"] == -32601
