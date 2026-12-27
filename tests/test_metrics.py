import json
from pathlib import Path

from wishboard import metrics as M


def test_collect_matrix_summarizes_reports(tmp_path: Path) -> None:
    root = tmp_path / "cases"
    a = root / "case-a"
    (a / "out").mkdir(parents=True)
    (a / "ir.json").write_text(json.dumps({
        "project": "a", "board_mm": [50, 40],
        "components": [
            {"ref": "J1", "part": "FPC", "footprint": "FPC", "edge": "right"},
            {"ref": "U1", "part": "IC", "footprint": "QFN"},
        ],
        "nets": [
            {"name": "VCC", "kind": "power", "endpoints": [{"ref": "U1", "pin": "1"}, {"ref": "J1", "pin": "1"}]},
            {"name": "GND", "kind": "ground", "endpoints": [{"ref": "U1", "pin": "2"}, {"ref": "J1", "pin": "2"}]},
        ],
    }), encoding="utf-8")
    (a / "eda.json").write_text(json.dumps({"layoutRules": {"autoEdgeLayout": True}}), encoding="utf-8")
    (a / "out" / "verify-report.json").write_text(json.dumps({"pass": True, "summary": {"passed": 10, "total": 10}}), encoding="utf-8")
    (a / "out" / "pcb-report.json").write_text(json.dumps({
        "pass": True, "drc": 0, "ratlines": 0, "tracks": 100, "vias": 10,
        "mountingHoles": [{"id": "x"}], "layoutPrecheck": {"ok": True},
        "routeWatchdog": {"timeoutMs": 780000},
    }), encoding="utf-8")
    mat = M.collect_matrix(root)
    assert mat["summary"]["cases"] == 1
    assert mat["summary"]["verifyPass"] == 1 and mat["summary"]["drcZero"] == 1
    assert mat["summary"]["autoLayoutDriven"] == 1
    row = mat["cases"][0]
    assert row["case"] == "case-a" and row["irEdgeRefs"] == 1
    assert row["fixedPlacementRefs"] == 0 and row["layoutPrecheckOk"] is True
    assert row["reviewBlockers"] is not None
