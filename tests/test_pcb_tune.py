import json
from pathlib import Path

from wishboard import impedance as I
from wishboard import pcb as P
from wishboard import verify as V
from wishboard.ir import DifferentialPair, IR


def _make_case(tmp_path: Path) -> Path:
    case = tmp_path / "tune"
    case.mkdir()
    ir = IR(
        project="tune", board_mm=(40.0, 50.0), components=[], nets=[],
        differential_pairs=[
            DifferentialPair(name="CLK", positive_net="P", negative_net="N", impedance_ohm=100.0),
            DifferentialPair(name="DATA", positive_net="D0P", negative_net="D0N", impedance_ohm=100.0),
        ],
    )
    ir.save(case / "ir.json")
    (case / "eda.json").write_text(json.dumps({
        "stackupModel": {
            "name": "unit-test-4l", "dielectricHeightMil": 8.28, "er": 4.3,
            "copperThicknessMil": 1.38, "gapMil": 6.0, "defaultTargetOhm": 100.0, "toleranceOhm": 5.0,
        },
        "diffPairRules": {"widthMil": 6.0, "gapMil": 6.0, "guardMil": 12.0},
        "lengthTune": {"enabled": True, "physicalFix": True, "targetResidualMil": 2.0},
    }), encoding="utf-8")
    return case


def test_diff_net_classes_and_route_js_use_solved_width(tmp_path: Path) -> None:
    case = _make_case(tmp_path)
    design = I.design(case)
    width = design["pairs"][0]["widthMil"]
    classes = P._diff_net_classes(case, design)
    assert len(classes) == 1
    assert classes[0]["name"] == "DIFF_1" and abs(classes[0]["width"] - width) < 1e-6
    assert classes[0]["nets"] == ["P", "N", "D0P", "D0N"]
    route = P._route_js(["GND"], P._pair_classes(case, design), {}, {}, classes)
    assert "DIFF_1" in route and "__CLASSES__" not in route
    stitch = P._stitch_js([], ["GND"], P._pair_classes(case, design), {}, {}, classes)
    assert "DIFF_1" in stitch and "__CLASSES__" not in stitch


def test_tune_config_and_js_placeholders(tmp_path: Path) -> None:
    case = _make_case(tmp_path)
    cfg = P._tune_config(case)
    assert cfg == {"enabled": True, "physicalFix": True, "targetResidualMil": 2.0}
    pairs = P._differential_pairs(case)
    js = P._tune_js((40.0, 50.0), pairs, cfg)
    for token in ("__TUNE_BOARD_W__", "__TUNE_BOARD_H__", "__TUNE_ENABLED__", "__TUNE_PHYS__",
                  "__TUNE_TARGET__", "__TUNE_PAIRS__"):
        assert token not in js
    assert "CLK" in js and "D0P" in js
    assert "differentailPairLenTolerMax" in js and "viaMoves" in js and "pairTrackWidths" in js

    (case / "eda.json").write_text(json.dumps({
        "lengthTune": {"enabled": False, "physicalFix": False, "targetResidualMil": 1.5},
    }), encoding="utf-8")
    off = P._tune_config(case)
    assert off == {"enabled": False, "physicalFix": False, "targetResidualMil": 1.5}
    js_off = P._tune_js((40.0, 50.0), pairs, off)
    assert "const TUNE_ENABLED = false, PHYS_ENABLED = false" in js_off


def test_verify_reports_length_tune_routed_widths_and_physical_fix(tmp_path: Path) -> None:
    case = tmp_path / "v"
    out = case / "out"
    out.mkdir(parents=True)
    ir = IR(
        project="v", board_mm=(40.0, 50.0),
        differential_pairs=[
            DifferentialPair(name="CLK", positive_net="P", negative_net="N", impedance_ohm=100.0),
            DifferentialPair(name="DATA", positive_net="D0P", negative_net="D0N", impedance_ohm=100.0),
        ],
    )
    report = {
        "pass": True, "ratlines": 0, "drc": 0, "tracks": 10, "vias": 2,
        "differentialPairs": [
            {"name": "CLK", "positiveNet": "P", "negativeNet": "N"},
            {"name": "DATA", "positiveNet": "D0P", "negativeNet": "D0N"},
        ],
        "impedanceDesign": {
            "model": {"name": "unit-test-4l"},
            "pairs": [
                {"name": "CLK", "widthMil": 8.5, "gapMil": 6.0, "estimatedOhm": 99.7, "withinTolerance": True},
                {"name": "DATA", "widthMil": 8.5, "gapMil": 6.0, "estimatedOhm": 99.7, "withinTolerance": True},
            ],
        },
        "pairTrackWidths": {"8.5": 204, "5": 64},
        "lengthTune": {
            "toleranceMil": 10.0, "pairs": [
                {"name": "CLK", "residualAfter": 2.0, "status": "tuned"},
                {"name": "DATA", "residualAfter": 9.8, "status": "within-tolerance"},
            ],
        },
        "physicalFix": {"viaMoves": [{"fromId": "a", "toId": "b"}], "deletedVias": [], "nudges": []},
    }
    (out / "pcb-report.json").write_text(json.dumps(report), encoding="utf-8")
    check = V._check_pcb(case, ir)
    assert check["ok"] is True
    assert "差分阻抗设计估算 2 对" in check["detail"]
    assert "布线实际线宽" in check["detail"] and "8.5mil×204" in check["detail"]
    assert "差分等长 2 对" in check["detail"] and "最大残差 9.80mil" in check["detail"]
    assert "物理 DRC 修复：移动过孔 1" in check["detail"]

    report["lengthTune"]["pairs"][0]["residualAfter"] = 12.0
    (out / "pcb-report.json").write_text(json.dumps(report), encoding="utf-8")
    bad = V._check_pcb(case, ir)
    assert bad["ok"] is False and "差分等长残差超容差：CLK" in bad["detail"]


def test_fixed_placement_config_and_prepare_js(tmp_path: Path) -> None:
    case = _make_case(tmp_path)
    eda = json.loads((case / "eda.json").read_text(encoding="utf-8"))
    eda["fixedPlacement"] = {
        "J1": {"xMm": 45.2, "yMm": 20.0, "rotation": -90},
        "J2": {"xMm": 8.25, "yMm": 20.0},
        "BAD": {"xMm": "x", "yMm": 1.0},
        "BAD2": "not-a-dict",
    }
    (case / "eda.json").write_text(json.dumps(eda), encoding="utf-8")
    fixed = P._fixed_placement(case)
    assert fixed == {
        "J1": {"xMm": 45.2, "yMm": 20.0, "rotation": -90.0},
        "J2": {"xMm": 8.25, "yMm": 20.0},
    }
    js = P._prepare_js((50.0, 40.0), fixed_placement=fixed)
    assert "__FIXED_PLACEMENT__" not in js
    assert "out.fixedPlacement" in js and '"J1"' in js and "-90.0" in js


def test_mounting_holes_config_and_prepare_js(tmp_path: Path) -> None:
    case = _make_case(tmp_path)
    eda = json.loads((case / "eda.json").read_text(encoding="utf-8"))
    eda["mountingHoles"] = [
        {"padNumber": "MH1", "xMm": 4.0, "yMm": 35.5, "holeMm": 3.2, "padMm": 5.8},
        {"xMm": 46.0, "yMm": 4.5, "holeMm": 3.2, "padMm": 5.8, "net": "GND"},
        {"xMm": 1.0, "yMm": 1.0, "holeMm": 3.0, "padMm": 3.0},
        "bad",
    ]
    (case / "eda.json").write_text(json.dumps(eda), encoding="utf-8")
    holes = P._mounting_holes(case)
    assert holes == [
        {"padNumber": "MH1", "xMm": 4.0, "yMm": 35.5, "holeMm": 3.2, "padMm": 5.8, "net": ""},
        {"padNumber": "MH2", "xMm": 46.0, "yMm": 4.5, "holeMm": 3.2, "padMm": 5.8, "net": "GND"},
    ]
    js = P._prepare_js((50.0, 40.0), mounting_holes=holes)
    assert "__MOUNTING_HOLES__" not in js
    assert "out.mountingHoles" in js and "MH1" in js
