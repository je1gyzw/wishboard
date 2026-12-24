import json

from wishboard import impedance as I
from wishboard import pcb as P
from wishboard import verify as V
from wishboard.ir import DifferentialPair, IR


def test_solve_diff_width_hits_100_ohm() -> None:
    width, z = I.solve_diff_width(100.0, height_mil=8.28, er=4.3, copper_mil=1.38, gap_mil=6.0)
    assert 6.0 < width < 12.0
    assert abs(z - 100.0) <= 0.5
    again = I.microstrip_diff_impedance(width, 6.0, 8.28, 4.3, 1.38)
    assert abs(again - z) < 0.05


def test_impedance_design_and_pcb_pair_classes(tmp_path) -> None:
    case = tmp_path / "imp"
    case.mkdir()
    ir = IR(
        project="imp", board_mm=(40.0, 50.0), components=[], nets=[],
        differential_pairs=[DifferentialPair(name="CLK", positive_net="P", negative_net="N", impedance_ohm=100.0)],
    )
    ir.save(case / "ir.json")
    (case / "eda.json").write_text(json.dumps({
        "stackupModel": {
            "name": "unit-test-4l", "dielectricHeightMil": 8.28, "er": 4.3,
            "copperThicknessMil": 1.38, "gapMil": 6.0, "defaultTargetOhm": 100.0, "toleranceOhm": 5.0,
        },
        "diffPairRules": {"widthMil": 6.0, "gapMil": 6.0, "guardMil": 12.0},
    }), encoding="utf-8")
    design = I.design(case)
    assert design is not None
    item = design["pairs"][0]
    assert item["withinTolerance"] is True and item["estimatedOhm"] <= 105.0
    assert item["widthMil"] > 6.0 and item["gapMil"] == 6.0
    pairs = P._differential_pairs(case, design)
    assert pairs[0]["width"] == item["widthMil"] and pairs[0]["gap"] == 6.0
    classes = P._pair_classes(case, design)
    assert classes[0]["width"] == item["widthMil"]


def test_verify_impedance_design_pass_and_fail(tmp_path) -> None:
    case = tmp_path / "v"
    out = case / "out"
    out.mkdir(parents=True)
    ir = IR(
        project="v", board_mm=(40.0, 50.0),
        differential_pairs=[DifferentialPair(name="CLK", positive_net="P", negative_net="N", impedance_ohm=100.0)],
    )
    report = {
        "pass": True, "ratlines": 0, "drc": 0, "tracks": 10, "vias": 2,
        "differentialPairs": [{"name": "CLK", "positiveNet": "P", "negativeNet": "N"}],
        "impedanceDesign": {
            "model": {"name": "unit-test-4l"},
            "pairs": [{"name": "CLK", "widthMil": 8.45, "gapMil": 6.0, "estimatedOhm": 100.0, "withinTolerance": True}],
        },
    }
    (out / "pcb-report.json").write_text(json.dumps(report), encoding="utf-8")
    check = V._check_pcb(case, ir)
    assert check["ok"] is True and "差分阻抗设计估算" in check["detail"]

    report["impedanceDesign"]["pairs"][0]["withinTolerance"] = False
    (out / "pcb-report.json").write_text(json.dumps(report), encoding="utf-8")
    bad = V._check_pcb(case, ir)
    assert bad["ok"] is False and "阻抗设计估算未达标" in bad["detail"]
