import json
import zipfile
from pathlib import Path

from wishboard import verify as verify_mod
from wishboard.ir import Component, DifferentialPair, Endpoint, IR, Net
from wishboard.orchestrator import run_pipeline
from wishboard.verify import verify_case

ROOT = Path(__file__).resolve().parents[1]


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def test_check_pcb_verifies_layers_stackup_and_diff_pairs(tmp_path: Path) -> None:
    case = tmp_path / "constraints"
    out = case / "out"
    out.mkdir(parents=True)
    ir = IR(
        project="constraints", board_mm=(40.0, 50.0), board_layers=4, board_thickness_mm=1.6,
        differential_pairs=[DifferentialPair(name="CLK", positive_net="P", negative_net="N", impedance_ohm=100.0)],
    )
    report = {
        "pass": True, "ratlines": 0, "drc": 0, "tracks": 10, "vias": 2, "layers": 4,
        "enabledCopperLayers": [1, 2, 15, 16],
        "stackup": {"totalThickness": 63.0, "unit": "mil", "layers": []},
        "differentialPairs": [{"name": "CLK", "positiveNet": "P", "negativeNet": "N"}],
    }
    _write_json(out / "pcb-report.json", report)
    check = verify_mod._check_pcb(case, ir)
    assert check["ok"] is True
    assert "4 层" in check["detail"] and "叠层板厚读回 1.600mm" in check["detail"]
    assert "差分对 1 对已创建/回读" in check["detail"] and "100.0Ω" in check["detail"]

    _write_json(out / "pcb-report.json", {**report, "layers": 2})
    assert verify_mod._check_pcb(case, ir)["ok"] is False

    _write_json(out / "pcb-report.json", {**report, "differentialPairs": []})
    check_missing = verify_mod._check_pcb(case, ir)
    assert check_missing["ok"] is False and "缺少差分对：CLK" in check_missing["detail"]


def make_complete_case(tmp_path: Path) -> Path:
    case = tmp_path / "mini"
    case.mkdir()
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
    ir.save(case / "ir.json")
    _write_json(case / "devices.json", {
        "summary": {"pass": True},
        "devices": [{"ref": "R1", "device": "Res_0805"}, {"ref": "R2", "device": "Res_0805"}],
    })
    project = tmp_path / "design" / "mini" / "mini.eprj3"
    (project.parent / "sch" / "Schematic1").mkdir(parents=True)
    (project.parent / "pcb").mkdir(parents=True)
    project.write_text("{}", encoding="utf-8")
    (project.parent / "sch" / "Schematic1" / "P1.esch2").write_text("{}", encoding="utf-8")
    (project.parent / "pcb" / "PCB1.epcb2").write_text("{}", encoding="utf-8")
    _write_json(case / "eda.json", {"eprj3": str(project)})

    out = case / "out"
    out.mkdir()
    _write_json(out / "schlayout-report.json", {
        "pass": True,
        "pages": [{"page": "P1", "pass": True, "overlaps": 0, "titleBlockHits": 0}],
        "rules": {"pass": True},
    })
    _write_json(out / "schematic-report.json", {
        "pass": True, "total": 4, "matched": 4,
        "missing": [], "wrong": [], "badNoConnect": [], "extra": [],
    })
    _write_json(out / "pcb-report.json", {
        "pass": True, "ratlines": 0, "drc": 0, "tracks": 10, "vias": 2,
        "files": {"Gerber.zip": {"saved": True}},
    })
    for name in ("BOM.csv", "PickAndPlace.csv", "Netlist.net"):
        (out / name).write_text("data\n", encoding="utf-8")
    with zipfile.ZipFile(out / "Gerber.zip", "w") as zf:
        for name in ("Gerber_TopLayer.GTL", "Gerber_BottomLayer.GBL",
                     "Gerber_BoardOutlineLayer.GKO", "Drill_PTH_Through.DRL"):
            zf.writestr(name, "x")
    return case


def test_verify_complete_case_passes(tmp_path: Path) -> None:
    case = make_complete_case(tmp_path)
    report = verify_case(case)
    assert report["pass"] is True
    assert report["failed"] == []
    assert report["summary"] == {"total": 10, "passed": 10, "failed": 0}
    written = json.loads((case / "out" / "verify-report.json").read_text(encoding="utf-8"))
    assert written["pass"] is True
    assert all(item["ok"] for item in written["checks"])


def test_verify_missing_reports_fails_with_actions(tmp_path: Path) -> None:
    case = tmp_path / "bare"
    case.mkdir()
    # 写一个结构合法的两器件 IR，保证失败来自缺失产物而不是 IR 自检
    ir = IR(
        project="bare", board_mm=(40.0, 30.0),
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
    ir.save(case / "ir.json")
    report = verify_case(case)
    assert report["pass"] is False
    assert {"mapping", "project", "schematic", "layout", "pcb", "artifacts"} <= set(report["failed"])
    assert report["nextActions"]


def test_verify_detects_pcb_failure_and_stale_schematic(tmp_path: Path) -> None:
    case = make_complete_case(tmp_path)
    pcb = json.loads((case / "out" / "pcb-report.json").read_text(encoding="utf-8"))
    pcb.update({
        "pass": False, "drc": 2, "ratlines": 1,
        "slotViolations": [{"obj1": "Track", "obj2": "Slot Region", "layers": [15, 12], "x": 123, "y": 456}],
    })
    _write_json(case / "out" / "pcb-report.json", pcb)
    sch = json.loads((case / "out" / "schematic-report.json").read_text(encoding="utf-8"))
    sch.update({"total": 3, "matched": 3})
    _write_json(case / "out" / "schematic-report.json", sch)

    report = verify_case(case, write=False)
    assert report["pass"] is False
    assert {"pcb", "schematic"} <= set(report["failed"])
    details = {item["id"]: item["detail"] for item in report["checks"]}
    assert "报告可能过期" in details["schematic"]
    assert "DRC 2" in details["pcb"] and "槽区 1 条" in details["pcb"]
    assert any("槽区违例 1 条" in action and "15" in action for action in report["nextActions"])


def test_verify_env_monitor_passes() -> None:
    report = verify_case(ROOT / "cases" / "env-monitor", write=False)
    assert report["pass"] is True, report["failed"]
    assert report["summary"]["failed"] == 0
    assert report["summary"]["total"] == 10


def _elec_checks(report: dict) -> dict[str, dict]:
    return {item["id"]: item for item in report["checks"]}


def test_verify_electrical_prechecks_detect_issues(tmp_path: Path) -> None:
    bad = tmp_path / "bad-elec"
    bad.mkdir()
    ir_model = IR(
        project="bad-elec", board_mm=(40.0, 30.0),
        components=[
            Component(ref="U1", part="MCU", footprint="LQFP-16"),
            Component(ref="R1", part="RES", footprint="R0805"),
            Component(ref="R2", part="RES", footprint="R0805"),
        ],
        nets=[
            Net(name="VCC", kind="power", endpoints=[Endpoint(ref="U1", pin="1"), Endpoint(ref="R1", pin="1")]),
            Net(name="GND", kind="ground", endpoints=[Endpoint(ref="U1", pin="2"), Endpoint(ref="R2", pin="1")]),
            Net(name="I2C_SDA", endpoints=[Endpoint(ref="U1", pin="3"), Endpoint(ref="U1", pin="4")]),
            Net(name="AGND", kind="power", endpoints=[Endpoint(ref="R1", pin="2"), Endpoint(ref="R2", pin="2")]),
        ],
    )
    ir_model.assert_valid()
    ir_model.save(bad / "ir.json")
    report_bad = verify_case(bad, write=False)
    c_bad = _elec_checks(report_bad)
    assert c_bad["i2cPullups"]["ok"] is False and "I2C_SDA" in c_bad["i2cPullups"]["detail"]
    assert c_bad["decoupling"]["ok"] is False and "U1" in c_bad["decoupling"]["detail"]
    assert c_bad["powerGround"]["ok"] is False and "AGND" in c_bad["powerGround"]["detail"]

    good = tmp_path / "good-elec"
    good.mkdir()
    good_ir = IR(
        project="good-elec", board_mm=(40.0, 30.0),
        components=[
            Component(ref="U1", part="MCU", footprint="LQFP-16"),
            Component(ref="R1", part="RES", footprint="R0805"),
            Component(ref="C1", part="CAP", footprint="C0805"),
        ],
        nets=[
            Net(name="VCC", kind="power", endpoints=[
                Endpoint(ref="U1", pin="1"), Endpoint(ref="R1", pin="2"), Endpoint(ref="C1", pin="1"),
            ]),
            Net(name="GND", kind="ground", endpoints=[Endpoint(ref="U1", pin="2"), Endpoint(ref="C1", pin="2")]),
            Net(name="SDA", endpoints=[Endpoint(ref="U1", pin="3"), Endpoint(ref="R1", pin="1")]),
        ],
    )
    good_ir.assert_valid()
    good_ir.save(good / "ir.json")
    c_good = _elec_checks(verify_case(good, write=False))
    assert c_good["i2cPullups"]["ok"] is True
    assert c_good["decoupling"]["ok"] is True
    assert c_good["powerGround"]["ok"] is True


def test_run_pipeline_verify_stage_uses_unified_verify(tmp_path: Path) -> None:
    case = make_complete_case(tmp_path)
    report = run_pipeline(case, start="verify", end="verify")
    assert report["pass"] is True
    assert report["stages"][0]["name"] == "verify"
    assert report["verify"]["pass"] is True
    assert (case / "out" / "run-report.json").exists()
    assert (case / "out" / "verify-report.json").exists()
