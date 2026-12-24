import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from wishboard import pcb as pcb_mod
from wishboard.cli import app

CASE = Path(__file__).resolve().parents[1] / "cases" / "practice-555"
runner = CliRunner()


def test_board_from_ir() -> None:
    assert pcb_mod.board_from_ir(CASE) == (40.0, 30.0)


def test_power_nets_from_ir() -> None:
    nets = pcb_mod.power_nets(CASE)
    assert set(nets) == {"VBUS", "GND", "BAT", "VCC"}


def test_prepare_js_carries_board_width_in_mil() -> None:
    code = pcb_mod._prepare_js((40.0, 30.0))
    assert "importChanges" in code
    assert str(round(40.0 * pcb_mod.MM_TO_MIL, 1)) in code
    assert "__BOARD_W__" not in code


def test_route_js_builds_power_classes() -> None:
    code = pcb_mod._route_js(["VBUS", "GND", "BAT", "VCC"])
    assert "startAutoRouting" in code
    assert '"name": "GND"' in code
    assert "__CLASSES__" not in code


def test_finish_js_targets_out_dir(tmp_path: Path) -> None:
    code = pcb_mod._finish_js(tmp_path)
    assert tmp_path.as_posix() in code
    assert "getGerberFile" in code and "getPickAndPlaceFile" in code


def make_case(tmp_path: Path) -> Path:
    """造一个只有 ir.json 的最小案例，避免测试写进真实案例目录。"""
    case = tmp_path / "mini-case"
    case.mkdir()
    (case / "ir.json").write_text(
        json.dumps({
            "project": "mini",
            "board_mm": [40.0, 30.0],
            "components": [{"ref": "R1", "part": "RES", "footprint": "R0805"}],
            "nets": [
                {"name": "VCC", "kind": "power", "endpoints": [{"ref": "R1", "pin": "1"}]},
                {"name": "GND", "kind": "ground", "endpoints": [{"ref": "R1", "pin": "2"}]},
            ],
        }, ensure_ascii=False),
        encoding="utf-8",
    )
    return case


def test_run_writes_report_and_passes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    case = make_case(tmp_path)
    calls = []

    def fake_invoke(session: str, code: str, *, timeout_ms: int = 0) -> dict:
        calls.append(code)
        if "importChanges" in code:
            return {"components": 27, "projectId": "p", "pcbUuid": "u"}
        if "startAutoRouting" in code:
            return {"state": "completed", "tracks": 354, "vias": 54, "ratlines": 0}
        return {"drc": 0, "drcByType": {}, "files": {"Gerber.zip": {"saved": True, "size": 1}}}

    monkeypatch.setattr(pcb_mod, "run_invoke", fake_invoke)
    report = pcb_mod.run(case, "session-x", out_dir=tmp_path / "out")
    # prepare → route → tune（物理修复/等长）→ finish：槽区绕行默认关闭（实测会破坏走线）
    assert len(calls) == 4
    assert report["slotFix"]["skipped"].startswith("disabled")
    assert report["stages"][2]["name"] == "tune"

    calls.clear()
    pcb_mod.run(case, "session-x", out_dir=tmp_path / "out2", slot_fix=True)
    # 显式打开才多一个 slotfix 阶段
    assert len(calls) == 5
    assert report["pass"] is True
    assert report["drc"] == 0
    written = json.loads((case / "out" / "pcb-report.json").read_text(encoding="utf-8"))
    assert written["components"] == 27


def test_run_fails_when_drc_not_zero(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    case = make_case(tmp_path)

    def fake_invoke(session: str, code: str, *, timeout_ms: int = 0) -> dict:
        if "importChanges" in code:
            return {"components": 27}
        if "startAutoRouting" in code:
            return {"state": "completed", "tracks": 1, "vias": 0, "ratlines": 3}
        return {"drc": 5, "drcByType": {}, "files": {}}

    monkeypatch.setattr(pcb_mod, "run_invoke", fake_invoke)
    report = pcb_mod.run(case, "session-x", out_dir=tmp_path / "out")
    assert report["pass"] is False


def test_cli_rejects_bad_board_format() -> None:
    result = runner.invoke(app, ["pcb", str(CASE), "--session", "x", "--board", "abc"])
    assert result.exit_code == 2
