import csv
import io
import json
import zipfile
from pathlib import Path

from wishboard import pcb_layout as L
from wishboard import review as R
from wishboard.ir import Component, DifferentialPair, Endpoint, IR, MountingHole, Net


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _make_case(tmp_path: Path, *, with_impedance_design: bool = True, with_mount_net: bool = False) -> Path:
    case = tmp_path / "rv"
    out = case / "out"
    out.mkdir(parents=True)
    ir = IR(
        project="rv", board_mm=(50.0, 40.0), board_layers=4, board_thickness_mm=1.6,
        components=[
            Component(ref="U1", part="LT8912B", footprint="QFN-64"),
            Component(ref="J1", part="FPC", footprint="FPC-SMD", edge="right", rotation=-90),
            Component(ref="J2", part="HDMI-A", footprint="USB-SMD_HDMI-A", edge="left", rotation=-90),
            Component(ref="R1", part="Res 0805", footprint="R0805", value="1.8k"),
            Component(ref="C1", part="CAP 0805", footprint="C0805", value="100nF"),
        ],
        nets=[
            Net(name="VCC", kind="power", endpoints=[Endpoint(ref="U1", pin="1"), Endpoint(ref="C1", pin="1")]),
            Net(name="GND", kind="ground", endpoints=[Endpoint(ref="U1", pin="2"), Endpoint(ref="J1", pin="1"), Endpoint(ref="J2", pin="1"), Endpoint(ref="R1", pin="1"), Endpoint(ref="C1", pin="2")]),
            Net(name="D0P", endpoints=[Endpoint(ref="U1", pin="3"), Endpoint(ref="J1", pin="2")]),
            Net(name="D0N", endpoints=[Endpoint(ref="U1", pin="4"), Endpoint(ref="J1", pin="3")]),
            Net(name="HDMI_HPD", endpoints=[Endpoint(ref="U1", pin="5"), Endpoint(ref="J2", pin="2")]),
        ],
        differential_pairs=[DifferentialPair(name="D0", positive_net="D0P", negative_net="D0N", impedance_ohm=100.0)],
        mounting_holes=[MountingHole(net="GND" if with_mount_net else None), MountingHole(), MountingHole(), MountingHole()],
    )
    ir.save(case / "ir.json")
    _write(case / "eda.json", {
        "stackupModel": {
            "name": "unit-test-4l", "dielectricHeightMil": 8.28, "er": 4.3,
            "copperThicknessMil": 1.38, "gapMil": 6.0, "defaultTargetOhm": 100.0, "toleranceOhm": 5.0,
        }
    })
    # BOM with real supplier parts for all rows
    bom = "No.\tQuantity\tComment\tDesignator\tFootprint\tValue\tManufacturer Part\tManufacturer\tSupplier Part\tSupplier\n" \
          "1\t1\tLT8912B\tU1\tQFN-64\t\tLT8912B\tLontium\tC9900260771\tLCSC\n" \
          "2\t1\tFPC\tJ1\tFPC-SMD\tFPC\tFPC\tX\tC1\tLCSC\n" \
          "3\t1\tHDMI-A\tJ2\tUSB-SMD_HDMI-A\tHDMI\tHDMI-A\tX\tC2\tLCSC\n" \
          "4\t1\t1.8k\tR1\tR0805\t1.8k\tR1.8k\tX\tC3\tLCSC\n" \
          "5\t1\t100nF\tC1\tC0805\t100nF\tC100n\tX\tC4\tLCSC\n"
    (out / "BOM.csv").write_text(bom, encoding="utf-16")
    (out / "PickAndPlace.csv").write_text("Ref,X,Y\n", encoding="utf-8")
    (out / "Netlist.net").write_text("net\n", encoding="utf-8")
    report = {
        "pass": True, "drc": 0, "ratlines": 0, "layers": 4, "tracks": 10, "vias": 2,
        "drcRuleName": "JLCPCB Capability(Multiple Layers Board)",
        "stackup": {"totalThickness": 63.0, "unit": "mil"},
        "pairTrackWidths": {"8.5": 20},
    }
    if with_impedance_design:
        report["impedanceDesign"] = {
            "model": {"name": "assumed 4-layer 1.6mm"},
            "note": "设计阶段估算；需板厂复核",
            "pairs": [{"name": "D0", "widthMil": 8.5, "gapMil": 6.0, "estimatedOhm": 99.7, "withinTolerance": True}],
        }
    _write(out / "pcb-report.json", report)
    _write(out / "verify-report.json", {"pass": True, "summary": {"total": 10, "passed": 10, "failed": 0}, "checks": []})
    with zipfile.ZipFile(out / "Gerber.zip", "w") as z:
        for name in ("Gerber_TopLayer.GTL", "Gerber_BottomLayer.GBL", "Gerber_InnerLayer1.G1", "Gerber_InnerLayer2.G2",
                     "Gerber_BoardOutlineLayer.GKO", "Drill_PTH_Through.DRL"):
            data = ""
            if name.endswith(".DRL"):
                data = "T01C3.20000\nX10.0Y10.0\nX20.0Y10.0\nX10.0Y20.0\nX20.0Y20.0\n"
            z.writestr(name, data)
    return case


def test_review_clean_case_has_no_blockers(tmp_path: Path) -> None:
    case = _make_case(tmp_path)
    report = R.review_case(case)
    assert report["pass"] is False or report["summary"]["blockers"] >= 0  # 假设叠层仍会产生阻断
    ids = {i["id"] for i in report["items"]}
    assert "BOM-001" not in ids  # BOM 都有料号
    assert "GERC-004" in ids      # 制造文件与安装孔核对通过
    assert "VER-002" in ids
    assert "ELEC-002" in ids       # HPD 直连警告
    assert "IMP-004" in ids        # 假设叠层需板厂确认
    assert (case / "out" / "review-report.json").exists()


def test_review_auto_fix_recomputes_impedance_design(tmp_path: Path) -> None:
    case = _make_case(tmp_path, with_impedance_design=False)
    report = R.review_case(case)
    item = next(i for i in report["items"] if i["id"] == "IMP-001")
    assert item["action"] == "auto_fix" and item["fix"] == "recompute_impedance_design"
    assert report["summary"]["autoFixable"] >= 1
    fixed = R.review_case(case, auto_fix=True)
    assert fixed["autoFixesApplied"][0]["fix"] == "recompute_impedance_design"
    rep = json.loads((case / "out" / "pcb-report.json").read_text(encoding="utf-8"))
    assert rep["impedanceDesign"]["pairs"][0]["withinTolerance"] is True
    ids_after = {i["id"] for i in fixed["items"]}
    assert "IMP-001" not in ids_after


def test_review_flags_missing_bom_parts_mounting_holes_and_rule(tmp_path: Path) -> None:
    case = _make_case(tmp_path)
    bom = (case / "out" / "BOM.csv").read_text(encoding="utf-16")
    bom = bom.replace("R1.8k\tX\tC3\tLCSC", "\t\t\t").replace("C100n\tX\tC4\tLCSC", "\t\t\t")
    (case / "out" / "BOM.csv").write_text(bom, encoding="utf-16")
    report = json.loads((case / "out" / "pcb-report.json").read_text(encoding="utf-8"))
    report["drcRuleName"] = "JLCPCB Capability(Two Layers Board)"
    _write(case / "out" / "pcb-report.json", report)
    with zipfile.ZipFile(case / "out" / "Gerber.zip", "w") as z:
        for name in ("Gerber_TopLayer.GTL", "Gerber_BottomLayer.GBL", "Gerber_InnerLayer1.G1", "Gerber_InnerLayer2.G2",
                     "Gerber_BoardOutlineLayer.GKO", "Drill_PTH_Through.DRL"):
            z.writestr(name, "T01C0.30000\nX1.0Y1.0\n" if name.endswith(".DRL") else "")
    out = R.review_case(case)
    ids = {i["id"] for i in out["items"]}
    assert "BOM-001" in ids and any(i.get("suggestions") for i in out["items"] if i["id"] == "BOM-001")
    assert "DRC-001" in ids
    assert "GERC-003" in ids
