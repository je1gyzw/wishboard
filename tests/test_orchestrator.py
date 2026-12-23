import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from wishboard import orchestrator as O
from wishboard.cli import app
from wishboard.ir import Component, Endpoint, IR, Net

runner = CliRunner()


def _mini_ir() -> IR:
    ir = IR(
        project="mini",
        board_mm=(40.0, 30.0),
        components=[
            Component(ref="R1", part="RES", footprint="R0805"),
            Component(ref="R2", part="RES", footprint="R0805"),
        ],
        nets=[
            Net(name="VCC", kind="power", endpoints=[Endpoint(ref="R1", pin="1"), Endpoint(ref="R2", pin="1")]),
            Net(name="GND", kind="ground", endpoints=[Endpoint(ref="R1", pin="2"), Endpoint(ref="R2", pin="2")]),
        ],
    )
    ir.assert_valid()
    return ir


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def make_ready_case(tmp_path: Path) -> Path:
    case = tmp_path / "ready"
    case.mkdir()
    _mini_ir().save(case / "ir.json")
    _write_json(case / "devices.json", {
        "summary": {"pass": True},
        "devices": [{"ref": "R1", "device": "Res_0805"}, {"ref": "R2", "device": "Res_0805"}],
    })
    _write_json(case / "modules.json", {"case": "ready", "modules": [], "order": ["R1", "R2"]})
    project = tmp_path / "design" / "mini" / "mini.eprj3"
    project.parent.mkdir(parents=True)
    project.write_text("{}", encoding="utf-8")
    _write_json(case / "eda.json", {"eprj3": str(project)})
    return case


def test_dry_run_plans_full_pipeline_for_new_wish(tmp_path: Path) -> None:
    case = tmp_path / "newcase"
    report = O.run_pipeline(case, wish="做一个测试板", dry_run=True)
    assert report["dryRun"] is True
    assert report["start"] == "plan"
    assert [s["name"] for s in report["stages"]] == list(O.STAGES)
    assert all(s["status"] == "planned" for s in report["stages"])
    assert not case.exists()


def test_auto_resume_existing_project_skips_place_and_runs_in_order(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    case = make_ready_case(tmp_path)
    calls: list[str] = []

    def fail_place(*args, **kwargs):
        raise AssertionError("已有工程时不应调用 place")

    monkeypatch.setattr(O.place_mod, "place", fail_place)
    monkeypatch.setattr(O.repair_mod, "run", lambda c, s: (calls.append("repair"), {"pass": True, "refs": 2, "changes": [], "unresolved": [], "stats": {}})[1])
    monkeypatch.setattr(O.schlayout_mod, "run", lambda c, s: (calls.append("layout"), {"pass": True, "planner": "connections", "pages": [{"page": "P1", "pass": True}], "titleBlock": {"ok": True}})[1])
    monkeypatch.setattr(O, "run_schematic", lambda c, s, project_dir=None: (calls.append("schematic"), {"pass": True, "total": 4, "matched": 4, "placed": 0, "noConnect": 0, "missing": [], "wrong": [], "badNoConnect": [], "extra": []})[1])
    monkeypatch.setattr(O, "run_pcb", lambda c, s, board_mm=None: (calls.append("pcb"), {"pass": True, "projectName": "mini", "boardMm": [40.0, 30.0], "components": 2, "tracks": 8, "vias": 2, "ratlines": 0, "drc": 0, "drcByType": {}, "routeState": "completed", "files": {"Gerber.zip": {"saved": True}}})[1])
    monkeypatch.setattr(O, "verify_case", lambda c: {"pass": True, "summary": {"passed": 7, "total": 7}, "failed": [], "nextActions": []})

    report = O.run_pipeline(case, session="sess", end="verify")
    assert report["pass"] is True
    assert report["start"] == "repair"
    assert calls == ["repair", "layout", "schematic", "pcb"]
    assert [s["name"] for s in report["stages"]] == ["repair", "layout", "schematic", "pcb", "verify"]
    assert all(s["status"] == "passed" for s in report["stages"])
    written = json.loads((case / "out" / "run-report.json").read_text(encoding="utf-8"))
    assert written["pass"] is True
    assert written["failedStage"] is None


def test_run_new_wish_executes_all_stages(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    case = tmp_path / "fresh"
    calls: list[str] = []

    def fake_plan(wish, *, client=None, out_dir=None):
        calls.append("plan")
        _mini_ir().save(Path(out_dir) / "ir.json")
        return {"title": "测试板", "model": "fake", "missing": [], "acceptance": 1,
                "specRetries": 0, "irRetries": 0, "stats": {"components": 2, "nets": 2, "endpoints": 4}}

    def fake_resolve(ir, *, session=None, limit=5):
        calls.append("map")
        return [], {"parts": 1, "components": 2, "matched": 2, "unmatched": [], "warnings": [], "pass": True}

    def fake_save(results, summary, target):
        calls.append("map.save")
        _write_json(Path(target), {"summary": summary, "devices": []})
        return Path(target)

    def fake_place(c, session, *, cols=6):
        calls.append("place")
        return {"pass": True, "projectName": "mini", "placed": 2, "failed": [], "session": "sess2"}

    monkeypatch.setattr(O.spec_agent, "plan", fake_plan)
    monkeypatch.setattr(O.mapping_mod, "resolve", fake_resolve)
    monkeypatch.setattr(O.mapping_mod, "save", fake_save)
    monkeypatch.setattr(O.place_mod, "place", fake_place)
    monkeypatch.setattr(O, "_declared_project", lambda c: tmp_path)
    monkeypatch.setattr(O.repair_mod, "run", lambda c, s: (calls.append("repair"), {"pass": True, "refs": 2, "changes": [], "unresolved": [], "stats": {}})[1])
    monkeypatch.setattr(O.schlayout_mod, "run", lambda c, s: (calls.append("layout"), {"pass": True, "planner": "connections", "pages": [{"page": "P1", "pass": True}], "titleBlock": {"ok": True}})[1])
    monkeypatch.setattr(O, "run_schematic", lambda c, s, project_dir=None: (calls.append("schematic"), {"pass": True, "total": 4, "matched": 4, "placed": 4, "noConnect": 0, "missing": [], "wrong": [], "badNoConnect": [], "extra": []})[1])
    monkeypatch.setattr(O, "run_pcb", lambda c, s, board_mm=None: (calls.append("pcb"), {"pass": True, "projectName": "mini", "boardMm": [40.0, 30.0], "components": 2, "tracks": 8, "vias": 2, "ratlines": 0, "drc": 0, "drcByType": {}, "routeState": "completed", "files": {"Gerber.zip": {"saved": True}}})[1])
    monkeypatch.setattr(O, "verify_case", lambda c: {"pass": True, "summary": {"passed": 7, "total": 7}, "failed": [], "nextActions": []})

    report = O.run_pipeline(case, wish="做一个测试板", session="sess1")
    assert report["pass"] is True
    assert calls == ["plan", "map", "map.save", "place", "repair", "layout", "schematic", "pcb"]
    assert [s["name"] for s in report["stages"]] == list(O.STAGES)
    assert report["session"] == "sess2"
    assert (case / "modules.json").exists()
    written = json.loads((case / "out" / "run-report.json").read_text(encoding="utf-8"))
    assert written["pass"] is True


def test_stage_failure_stops_pipeline_and_records_next_actions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    case = tmp_path / "fail"
    case.mkdir()
    _mini_ir().save(case / "ir.json")
    calls: list[str] = []

    def fake_resolve(ir, *, session=None, limit=5):
        calls.append("map")
        return [], {"parts": 1, "components": 2, "matched": 1, "unmatched": [{"ref": "R2"}], "warnings": [], "pass": False}

    monkeypatch.setattr(O.mapping_mod, "resolve", fake_resolve)
    monkeypatch.setattr(O.mapping_mod, "save", lambda r, s, t: (calls.append("map.save"), t)[1])
    monkeypatch.setattr(O.place_mod, "place", lambda *a, **k: (calls.append("place"), {})[1])

    report = O.run_pipeline(case, session="sess", start="map", end="place")
    assert report["pass"] is False
    assert report["failedStage"] == "map"
    assert calls == ["map", "map.save"]
    assert report["nextActions"]
    stage = report["stages"][0]
    assert stage["status"] == "failed"
    assert stage["nextActions"]


def test_retry_recovers_exception_on_idempotent_stage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    case = make_ready_case(tmp_path)
    attempts = {"n": 0}

    def flaky(c, s):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise RuntimeError("EDA busy")
        return {"pass": True, "refs": 2, "changes": [], "unresolved": [], "stats": {}}

    monkeypatch.setattr(O.repair_mod, "run", flaky)
    report = O.run_pipeline(case, session="sess", start="repair", end="repair", retries=1)
    assert report["pass"] is True
    assert attempts["n"] == 2
    assert report["stages"][0]["attempts"] == 2


def test_place_is_not_retried(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    case = tmp_path / "placefail"
    case.mkdir()
    _mini_ir().save(case / "ir.json")
    attempts = {"n": 0}

    def boom(c, s, *, cols=6):
        attempts["n"] += 1
        raise RuntimeError("createProject failed")

    monkeypatch.setattr(O.place_mod, "place", boom)
    report = O.run_pipeline(case, session="sess", start="place", end="place", retries=3)
    assert report["pass"] is False
    assert report["failedStage"] == "place"
    assert attempts["n"] == 1
    assert report["stages"][0]["status"] == "error"


def test_cli_run_dry_run_and_missing_case(tmp_path: Path) -> None:
    result = runner.invoke(app, ["run", "做一个测试板", "--case", str(tmp_path / "x"), "--dry-run", "--json"])
    assert result.exit_code == 0
    assert "plan" in result.output and "verify" in result.output
    result_auto = runner.invoke(app, [
        "run", "做一个测试板", "--case", str(tmp_path / "x"), "--dry-run", "--auto-fix", "--json",
    ])
    assert result_auto.exit_code == 0 and "autoFix" in result_auto.output
    result2 = runner.invoke(app, ["run", "--dry-run"])
    assert result2.exit_code == 2


def test_auto_fix_reruns_schematic_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    case = make_ready_case(tmp_path)
    calls = {"n": 0}

    def flaky_schematic(c, s, project_dir=None):
        calls["n"] += 1
        if calls["n"] == 1:
            return {
                "pass": False, "total": 4, "matched": 3, "placed": 0, "noConnect": 0,
                "missing": [{"ref": "R1", "pin": "1", "want": "VCC"}],
                "wrong": [], "badNoConnect": [], "extra": [],
            }
        return {
            "pass": True, "total": 4, "matched": 4, "placed": 1, "noConnect": 0,
            "missing": [], "wrong": [], "badNoConnect": [], "extra": [],
        }

    monkeypatch.setattr(O, "run_schematic", flaky_schematic)
    report = O.run_pipeline(case, session="sess", start="schematic", end="schematic", auto_fix=True)
    assert report["pass"] is True
    assert calls["n"] == 2
    stage = report["stages"][0]
    assert stage["attempts"] == 2
    assert stage["autoFixes"][0]["kind"] == "rerun-schematic"
    assert report["autoFix"] == {
        "enabled": True,
        "applied": [{"stage": "schematic", "kind": "rerun-schematic", "detail": stage["autoFixes"][0]["detail"], "attempt": 1}],
    }

    # 默认关闭 auto-fix：失败一次即停
    calls["n"] = 0

    def always_fail(c, s, project_dir=None):
        calls["n"] += 1
        return {"pass": False, "total": 4, "matched": 3, "placed": 0, "noConnect": 0,
                "missing": [{"ref": "R1", "pin": "1", "want": "VCC"}],
                "wrong": [], "badNoConnect": [], "extra": []}

    monkeypatch.setattr(O, "run_schematic", always_fail)
    report2 = O.run_pipeline(case, session="sess", start="schematic", end="schematic", auto_fix=False)
    assert report2["pass"] is False and calls["n"] == 1
    assert report2["autoFix"] == {"enabled": False, "applied": []}


def test_auto_fix_pcb_falls_back_to_legacy_layout_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    case = make_ready_case(tmp_path)
    calls: list = []

    def fake_pcb(c, s, board_mm=None, layout_rules=None):
        calls.append(layout_rules)
        if layout_rules is None:
            return {
                "pass": False, "layoutRules": {"enabled": True, "near": {"planned": 2, "placed": 1, "fallback": 1}},
                "ratlines": 2, "drc": 1, "tracks": 10, "vias": 1, "files": {}, "boardMm": [40.0, 30.0], "components": 2,
            }
        return {
            "pass": True, "layoutRules": {"enabled": False, "near": {"planned": 0, "placed": 0, "fallback": 0}},
            "ratlines": 0, "drc": 0, "tracks": 12, "vias": 2,
            "files": {"Gerber.zip": {"saved": True}}, "boardMm": [40.0, 30.0], "components": 2,
        }

    monkeypatch.setattr(O, "run_pcb", fake_pcb)
    report = O.run_pipeline(case, session="sess", start="pcb", end="pcb", auto_fix=True)
    assert report["pass"] is True
    assert calls == [None, False]
    stage = report["stages"][0]
    assert stage["attempts"] == 2
    assert stage["autoFixes"][0]["kind"] == "disable-layout-rules"
    assert report["autoFix"]["enabled"] is True and len(report["autoFix"]["applied"]) == 1
    assert report["autoFix"]["applied"][0]["stage"] == "pcb"

    # 回退后仍失败：不再无限重试（总共恰好 2 次）
    calls.clear()

    def always_fail(c, s, board_mm=None, layout_rules=None):
        calls.append(layout_rules)
        return {
            "pass": False, "layoutRules": {"enabled": layout_rules is None},
            "ratlines": 3, "drc": 2, "tracks": 5, "vias": 0, "files": {},
            "boardMm": [40.0, 30.0], "components": 2,
        }

    monkeypatch.setattr(O, "run_pcb", always_fail)
    report2 = O.run_pipeline(case, session="sess", start="pcb", end="pcb", auto_fix=True)
    assert report2["pass"] is False and report2["failedStage"] == "pcb"
    assert calls == [None, False]
    assert report2["stages"][0]["attempts"] == 2
    assert len(report2["autoFix"]["applied"]) == 1
    assert report2["nextActions"]


def test_auto_fix_pcb_enables_slot_fix_on_slot_drc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    case = make_ready_case(tmp_path)
    calls: list = []

    def fake_pcb(c, s, board_mm=None, layout_rules=None, slot_fix=False):
        calls.append((layout_rules, slot_fix))
        if not slot_fix:
            return {
                "pass": False,
                "layoutRules": {"enabled": True, "near": {"planned": 2, "placed": 2, "fallback": 0}},
                "ratlines": 0, "drc": 5, "drcByType": {"Track-Slot Region": 5},
                "slotViolations": [],  # 兼容旧报告只有 drcByType、没有明细的情况
                "tracks": 577, "vias": 61,
                "files": {"Gerber.zip": {"saved": True}}, "boardMm": [240.0, 180.0], "components": 38,
            }
        return {
            "pass": True,
            "layoutRules": {"enabled": True, "near": {"planned": 2, "placed": 2, "fallback": 0}},
            "ratlines": 0, "drc": 0, "drcByType": {}, "slotViolations": [],
            "slotFix": {"kept": True, "applied": [{"net": "CC1"}], "remaining": 0, "drcTotal": 0},
            "tracks": 585, "vias": 61,
            "files": {"Gerber.zip": {"saved": True}}, "boardMm": [240.0, 180.0], "components": 38,
        }

    monkeypatch.setattr(O, "run_pcb", fake_pcb)
    report = O.run_pipeline(case, session="sess", start="pcb", end="pcb", auto_fix=True)
    assert report["pass"] is True
    assert calls == [(None, False), (None, True)]
    stage = report["stages"][0]
    assert stage["attempts"] == 2
    assert stage["summary"]["slotDrc"] == 0 and stage["summary"]["slotFixApplied"] is True
    assert stage["autoFixes"][0]["kind"] == "enable-slot-fix"
    assert report["autoFix"]["applied"][0]["kind"] == "enable-slot-fix"

    # 槽区绕行后仍失败时，不再重复启用，随后才回退传统布局规则
    calls.clear()

    def slot_always_fail(c, s, board_mm=None, layout_rules=None, slot_fix=False):
        calls.append((layout_rules, slot_fix))
        return {
            "pass": False, "layoutRules": {"enabled": layout_rules is not False, "near": {}},
            "ratlines": 0, "drc": 5, "drcByType": {"Track-Slot Region": 5},
            "slotViolations": [], "slotFix": {"kept": False, "remaining": 5, "drcTotal": 5},
            "tracks": 577, "vias": 61, "files": {"Gerber.zip": {"saved": True}},
            "boardMm": [240.0, 180.0], "components": 38,
        }

    monkeypatch.setattr(O, "run_pcb", slot_always_fail)
    report2 = O.run_pipeline(case, session="sess", start="pcb", end="pcb", auto_fix=True)
    assert report2["pass"] is False and report2["failedStage"] == "pcb"
    assert calls == [(None, False), (None, True), (False, True)]
    assert [f["kind"] for f in report2["autoFix"]["applied"]] == ["enable-slot-fix", "disable-layout-rules"]
