import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from wishboard import pcb as P
from wishboard import pcb_layout as L
from wishboard import spec_agent
from wishboard.ir import Component, DifferentialPair, Endpoint, IR, MountingHole, Net
from wishboard.spec import WishSpec


def _write_case(tmp_path: Path, *, board=(50.0, 40.0), eda=None, ir_extra=None) -> Path:
    case = tmp_path / "case"
    case.mkdir(parents=True)
    comps = [
        Component(ref="J2", part="HDMI-A", footprint="USB-SMD_HDMI-A"),
        Component(ref="J1", part="FH41-15S-0.5SH", footprint="FPC-SMD_15P-P0.50_FH41-15S-0.5SH"),
        Component(ref="J3", part="XH2.54-2PIN-直针", footprint="CONN-TH_XH2.54-2P"),
        Component(ref="J4", part="XH2.54_4P_直插", footprint="CONN-TH_4P-P2.50-XH2.54-4P"),
        Component(ref="U1", part="LT8912B", footprint="QFN-64"),
    ]
    nets = [
        Net(name="VCC", kind="power", endpoints=[Endpoint(ref=c.ref, pin="9") for c in comps]),
        Net(name="GND", kind="ground", endpoints=[Endpoint(ref=c.ref, pin="10") for c in comps]),
        Net(name="D0P", endpoints=[Endpoint(ref="U1", pin="3"), Endpoint(ref="J1", pin="1")]),
        Net(name="D0N", endpoints=[Endpoint(ref="U1", pin="4"), Endpoint(ref="J1", pin="2")]),
        Net(name="CLKP", endpoints=[Endpoint(ref="U1", pin="5"), Endpoint(ref="J2", pin="3")]),
        Net(name="CLKN", endpoints=[Endpoint(ref="U1", pin="6"), Endpoint(ref="J2", pin="4")]),
    ]
    data = {
        "project": "edge-auto",
        "board_mm": list(board),
        "components": [c.model_dump() for c in comps],
        "nets": [n.model_dump() for n in nets],
        "differential_pairs": [
            {"name": "D0", "positive_net": "D0P", "negative_net": "D0N", "impedance_ohm": 100.0},
            {"name": "CLK", "positive_net": "CLKP", "negative_net": "CLKN", "impedance_ohm": 100.0},
        ],
    }
    if ir_extra:
        data.update(ir_extra)
    ir = IR.model_validate(data)
    ir.assert_valid()
    ir.save(case / "ir.json")
    if eda is not None:
        (case / "eda.json").write_text(json.dumps(eda, ensure_ascii=False, indent=2), encoding="utf-8")
    return case


def test_ir_edge_rotation_and_mounting_hole_validation(tmp_path: Path) -> None:
    comp = Component(ref="J1", part="FPC", footprint="FPC-SMD", edge="right", rotation=-90)
    assert comp.edge == "right" and comp.rotation == -90
    with pytest.raises(ValidationError):
        Component(ref="J1", part="FPC", footprint="FPC", edge="diagonal")

    hole = MountingHole()
    assert (hole.hole_mm, hole.pad_mm) == (3.2, 5.8)
    with pytest.raises(ValidationError):
        MountingHole(hole_mm=3.2, pad_mm=3.2)
    with pytest.raises(ValidationError):
        MountingHole(x_mm=4.0)

    case = tmp_path / "bad-ir"
    case.mkdir()
    ir = IR(
        project="bad", board_mm=(50.0, 40.0),
        components=[Component(ref="U1", part="IC", footprint="QFP"),
                    Component(ref="R1", part="RES", footprint="R0805")],
        nets=[
            Net(name="VCC", kind="power", endpoints=[Endpoint(ref="U1", pin="1"), Endpoint(ref="R1", pin="1")]),
            Net(name="GND", kind="ground", endpoints=[Endpoint(ref="U1", pin="2"), Endpoint(ref="R1", pin="2")]),
        ],
        mounting_holes=[
            MountingHole(x_mm=60.0, y_mm=4.0, pad_number="MH1"),
            MountingHole(net="NO_SUCH_NET", pad_number="MH1"),
        ],
    )
    codes = {issue.code for issue in ir.check()}
    assert "MOUNTING_HOLE_OUT_OF_BOARD" in codes
    assert "MOUNTING_HOLE_NET" in codes
    assert "MOUNTING_HOLE_DUPLICATE" in codes


def test_wish_spec_interface_sides_and_mounting_fields(tmp_path: Path) -> None:
    spec = WishSpec(
        title="t", summary="s",
        interface_sides={"HDMI": "Left", "MIPI": "right", "电源": "top"},
        mounting_holes=4, mounting_hole_mm=3.2, mounting_hole_pad_mm=5.8,
    )
    assert spec.interface_sides == {"HDMI": "left", "MIPI": "right", "电源": "top"}
    assert spec.mounting_holes == 4
    with pytest.raises(ValidationError):
        WishSpec(title="t", summary="s", interface_sides={"HDMI": "middle"})
    with pytest.raises(ValidationError):
        WishSpec(title="t", summary="s", mounting_holes=99)
    assert "interface_sides" in spec_agent.SPEC_SYSTEM and "mounting_holes" in spec_agent.SPEC_SYSTEM
    assert "edge" in spec_agent.IR_SYSTEM and "mounting_holes" in spec_agent.IR_SYSTEM


def test_auto_four_edge_layout_assigns_sides_and_rotations(tmp_path: Path) -> None:
    case = _write_case(tmp_path, eda={"layoutRules": {"autoEdgeLayout": True}})
    edges = L.compute_edge_layout(case)
    by_ref = {item["ref"]: item for item in edges}
    assert set(by_ref) == {"J1", "J2", "J3", "J4"}
    assert by_ref["J2"]["side"] == "left" and by_ref["J2"]["rotation"] == -90.0
    assert by_ref["J1"]["side"] == "right" and by_ref["J1"]["rotation"] == -90.0
    assert by_ref["J3"]["side"] == "top" and by_ref["J3"]["rotation"] == 0.0
    assert by_ref["J4"]["side"] == "bottom" and by_ref["J4"]["rotation"] == 0.0
    merged = P._edge_refs(case)
    m = {item["ref"]: item for item in merged}
    assert m["J1"]["side"] == "right" and m["J1"]["rotation"] == -90.0


def test_ir_component_edge_overrides_auto_and_explicit_rotation(tmp_path: Path) -> None:
    case = _write_case(tmp_path)
    ir = IR.load(case / "ir.json")
    ir.components[0].edge = "top"
    ir.components[0].rotation = 45
    ir.save(case / "ir.json")
    edges = P._edge_refs(case)
    j2 = next(item for item in edges if item["ref"] == "J2")
    assert j2["side"] == "top" and j2["rotation"] == 45.0 and j2.get("fromIr") is True


def test_mounting_holes_auto_corners_from_ir_and_eda_override(tmp_path: Path) -> None:
    case = _write_case(tmp_path, ir_extra={"mounting_holes": [{}, {}, {}, {}]})
    holes = P._mounting_holes(case)
    assert [h["padNumber"] for h in holes] == ["MH1", "MH2", "MH3", "MH4"]
    assert [(h["xMm"], h["yMm"]) for h in holes] == [
        (4.0, 36.0), (46.0, 36.0), (4.0, 4.0), (46.0, 4.0),
    ]
    # eda 显式同号安装孔优先生效；IR 其余孔继续自动排布
    case2 = _write_case(tmp_path / "second", ir_extra={"mounting_holes": [{}, {}, {}, {}]}, eda={
        "mountingHoles": [{"padNumber": "MH1", "xMm": 5.0, "yMm": 35.0, "holeMm": 3.2, "padMm": 5.8}],
    })
    holes2 = P._mounting_holes(case2)
    assert holes2[0]["xMm"] == 5.0 and holes2[0]["yMm"] == 35.0
    assert len(holes2) == 4


def test_fanout_targets_and_plan_summary(tmp_path: Path) -> None:
    case = _write_case(tmp_path, eda={"layoutRules": {"autoEdgeLayout": True}})
    ir = IR.load(case / "ir.json")
    assert L.compute_fanout_targets(ir) == ["U1"]
    plan = L.build_layout_plan(case)
    assert plan["enabled"] is True
    assert plan["config"]["fanoutKeepoutMil"] == 100
    assert plan["fanoutTargets"] == ["U1"]
    assert len(plan["edgeLayout"]) == 4
    assert plan["mountingHoles"] == []
    assert plan["summary"]["edgeLayout"] == 4 and plan["summary"]["fanoutTargets"] == 1


def test_prepare_and_route_js_have_rotation_obstacle_and_watchdog(tmp_path: Path) -> None:
    case = _write_case(tmp_path, eda={"layoutRules": {"autoEdgeLayout": True}, "routeWatchdog": {"timeoutMs": 120000, "stallMs": 30000}})
    plan = L.build_layout_plan(case)
    code = P._prepare_js((50.0, 40.0), layout_plan=plan, edge_refs=P._edge_refs(case), mounting_holes=P._mounting_holes(case))
    for token in ("__EDGE_REFS__", "__MOUNTING_HOLES__", "__LAYOUT_PLAN__"):
        assert token not in code
    for needle in ("forcedRot", "edgeBoxes", "obstacleAvoid", "FANOUT_TARGETS", "MH_CFG"):
        assert needle in code
    wd = P._route_watchdog(case)
    assert wd == {"timeoutMs": 120000, "stallMs": 30000}
    route = P._route_js(["GND"], watchdog=wd)
    assert "__ROUTE_TIMEOUT_MS__" not in route and "__ROUTE_STALL_MS__" not in route
    assert "120000" in route and "30000" in route
    assert "cancelAutoJob" in route and "getAutoJobLog" in route and "watchdog" in route
    default_wd = P._route_watchdog(tmp_path / "no-config")
    assert default_wd["timeoutMs"] == 780000 and default_wd["stallMs"] == 0
