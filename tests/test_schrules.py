from wishboard import schrules as R
from wishboard import schlayout as S
from wishboard.ir import Component, IR


def test_title_block_check_ok_and_missing():
    cfg = {"company": "ACME", "drawn": "alice", "reviewed": "bob", "partNumber": "P-001", "version": "V1.2"}
    rb = {"Company": "ACME", "Drawed": "alice", "Reviewed": "bob", "Part Number": "P-001", "Version": "V1.2"}
    ok = R.check_title_block(cfg, rb)
    assert ok["ok"] is True and not ok["mismatch"]
    bad = R.check_title_block({"company": "ACME", "drawn": "", "reviewed": "bob", "partNumber": "P-001", "version": "V1.2"}, rb)
    assert bad["ok"] is False and "drawn" in bad["missingConfig"]
    mismatch = R.check_title_block(cfg, {**rb, "Company": "嘉立创EDA"})
    assert mismatch["ok"] is False and mismatch["mismatch"][0]["field"] == "Company"


def test_check_near_distance_and_threshold():
    part_pins = {
        "U2": {"pins": [{"n": "7", "dx": 0.0, "dy": 50.0}, {"n": "1", "dx": -20.0, "dy": -50.0}]},
        "C5": {"pins": [{"n": "1", "dx": -10.0, "dy": 0.0}, {"n": "2", "dx": 10.0, "dy": 0.0}]},
    }
    net_of = {("U2", "7"): "VCC", ("C5", "1"): "VCC", ("C5", "2"): "GND"}
    pin_pos = {("U2", "7"): (100.0, 100.0), ("U2", "1"): (80.0, 0.0), ("C5", "1"): (120.0, 100.0), ("C5", "2"): (140.0, 100.0)}
    near = {"C5": {"target": "U2", "pin": "7", "kind": "decap", "maxMil": 60}}
    res = R.check_near(near, pin_pos, net_of, {"U2", "C5"}, part_pins)
    assert res["ok"] and res["items"][0]["distMil"] == 20.0
    far = {("U2", "7"): (100.0, 100.0), ("C5", "1"): (200.0, 100.0)}
    res2 = R.check_near(near, far, net_of, {"U2", "C5"}, part_pins)
    assert not res2["ok"] and res2["failed"][0]["ref"] == "C5"
    # maxMil 未配置时按 kind 取默认阈值
    assert R.near_max_mil({"kind": "crystal"}) == 40.0


def test_check_flow_requires_column_major_order():
    blocks = [
        {"name": "A", "x": 40, "y": 40, "flow": 1},
        {"name": "B", "x": 40, "y": 300, "flow": 2},
        {"name": "C", "x": 400, "y": 40, "flow": 3},
    ]
    assert R.check_flow(blocks)["ok"] is True
    # 流程 1 被放到最右列：几何顺序 B(2),C(3),A(1) != A,B,C
    wrong = [
        {"name": "A", "x": 400, "y": 40, "flow": 1},
        {"name": "B", "x": 40, "y": 40, "flow": 2},
        {"name": "C", "x": 40, "y": 300, "flow": 3},
    ]
    assert R.check_flow(wrong)["ok"] is False


def test_near_candidates_respect_radius_and_side():
    parts = {
        "U2": {"pins": [{"n": "7", "dx": 0.0, "dy": 50.0, "side": "top"}]},
        "C5": {"pins": [{"n": "1", "dx": -10.0, "dy": 0.0, "side": "left"}, {"n": "2", "dx": 10.0, "dy": 0.0, "side": "right"}]},
    }
    net_of = {("U2", "7"): "VCC", ("C5", "1"): "VCC", ("C5", "2"): "GND"}
    cands = S._near_pin_candidates(parts, net_of, "C5", {"target": "U2", "pin": "7", "kind": "decap", "maxMil": 60})
    assert cands
    import math
    for sc, dx, dy in cands:
        assert math.hypot(dx - 10.0, dy - 50.0) <= 62.0 + 1e-6  # C5 引脚1 与 U2.7 距离在阈值内
        assert dy > 50.0  # 放在 top 引脚上方


def test_auto_modules_are_functional_and_flow_numbered():
    ir = IR(project="t", board_mm=(20, 20), components=[
        Component(ref="USB-C1", part="TYPE-C-16PIN", footprint="f"),
        Component(ref="U7", part="AMS1117-3.3", footprint="f"),
        Component(ref="U1", part="STM32F103C8T6", footprint="f"),
        Component(ref="C1", part="CAP_0805", footprint="f"),
    ], nets=[])
    mods = S._auto_modules(ir)
    names = [m["name"] for m in mods]
    assert "电源入口与接口" in names and "电源转换与稳压" in names and "主控核心" in names and "去耦与滤波电容" in names
    assert [m["flow"] for m in mods] == sorted(m["flow"] for m in mods)
    assert all(m.get("function") and m.get("domain") for m in mods)


def test_check_domains_requires_valid_and_contiguous():
    mods = [
        {"name": "A", "domain": "power", "flow": 1},
        {"name": "B", "domain": "power", "flow": 2},
        {"name": "C", "domain": "digital", "flow": 3},
        {"name": "D", "domain": "mixed", "flow": 4},
    ]
    assert R.check_domains(mods)["ok"] is True
    bad = mods + [{"name": "E", "domain": "power", "flow": 5}]
    res = R.check_domains(bad)
    assert not res["ok"] and any(v["err"] == "DOMAIN_NOT_CONTIGUOUS" for v in res["violations"])
    assert not R.check_domains([{"name": "A", "domain": "weird", "flow": 1}])["ok"]


def test_check_grounding_single_and_multiple():
    from wishboard.ir import Component, Endpoint, IR, Net
    single = IR(project="t", board_mm=(10, 10), components=[Component(ref="U1", part="p", footprint="f")],
                nets=[Net(name="GND", kind="ground", endpoints=[Endpoint(ref="U1", pin="1")])])
    assert R.check_grounding(single)["ok"] is True
    comps = [Component(ref="U1", part="p", footprint="f"), Component(ref="U2", part="p", footprint="f"), Component(ref="R1", part="0R", footprint="f")]
    nets = [
        Net(name="AGND", kind="ground", endpoints=[Endpoint(ref="U1", pin="1")]),
        Net(name="PGND", kind="ground", endpoints=[Endpoint(ref="U2", pin="1")]),
    ]
    untied = IR(project="t", board_mm=(10, 10), components=comps, nets=nets)
    assert R.check_grounding(untied)["ok"] is False
    # 0Ω 跨接器件两端分别接 AGND/PGND，则两个地网络汇接
    nets2 = [
        Net(name="AGND", kind="ground", endpoints=[Endpoint(ref="U1", pin="1"), Endpoint(ref="R1", pin="1")]),
        Net(name="PGND", kind="ground", endpoints=[Endpoint(ref="U2", pin="1"), Endpoint(ref="R1", pin="2")]),
    ]
    tied2 = IR(project="t", board_mm=(10, 10), components=comps, nets=nets2)
    assert R.check_grounding(tied2)["ok"] is True
    assert R.check_grounding(tied2)["ties"][0]["ref"] == "R1"


def test_check_net_names_lint():
    from wishboard.ir import Component, Endpoint, IR, Net
    c = [Component(ref="U1", part="p", footprint="f"), Component(ref="U2", part="p", footprint="f")]
    good = IR(project="t", board_mm=(10, 10), components=c, nets=[
        Net(name="VCC_3V3", kind="power", endpoints=[Endpoint(ref="U1", pin="1"), Endpoint(ref="U2", pin="1")]),
        Net(name="NC_U1_2", kind="noconnect", endpoints=[Endpoint(ref="U1", pin="2")]),
    ])
    assert R.check_net_names(good)["ok"] is True
    bad = IR(project="t", board_mm=(10, 10), components=c, nets=[
        Net(name="$1N2", kind="signal", endpoints=[Endpoint(ref="U1", pin="1"), Endpoint(ref="U2", pin="1")]),
    ])
    res = R.check_net_names(bad)
    assert not res["ok"] and "$1N2" in res["bad"]


def test_check_wires_notes_version_helpers():
    assert R.check_wires(3, 3, [])["ok"] is True
    assert R.check_wires(3, 2, [])["ok"] is False
    assert R.check_wires(2, 2, ["X"])["ok"] is False
    assert R.check_notes(2, 2, [])["ok"] is True
    assert R.check_notes(2, 1, ["NO_SPACE"])["ok"] is False
    cfg = {"version": "V1.0"}
    assert R.check_version(cfg, "V1.0", ["REV-01.json"])["ok"] is True
    assert R.check_version(cfg, "V2.0")["ok"] is False
    assert R.check_version({"version": ""})["ok"] is False


def test_split_module_groups_contiguous_and_respects_planner():
    mods = [{"name": f"M{i}"} for i in range(5)]

    def planner(group):
        if any(m["name"] == "BAD" for m in group):
            return None
        return {"ok": True} if len(group) <= 2 else None

    groups = R.split_module_groups(mods, planner)
    assert groups is not None
    flat = [m["name"] for g in groups for m in g]
    assert flat == [f"M{i}" for i in range(5)]
    assert all(len(g) <= 2 for g in groups)
    assert all(planner(g) is not None for g in groups)
    assert R.split_module_groups([{"name": "BAD"}], lambda g: None) is None
    assert R.split_module_groups([{"name": "BAD"}, {"name": "M"}], lambda g: None) is None


def test_power_tree_lines_auto_and_explicit():
    from wishboard import schlayout as S
    from wishboard.ir import Component, Endpoint, IR, Net
    comps = [Component(ref="U7", part="AMS1117-3.3", footprint="f"),
             Component(ref="U1", part="STM32F103", footprint="f"),
             Component(ref="C1", part="CAP_0805", footprint="f")]
    nets = [
        Net(name="V5", kind="power", endpoints=[Endpoint(ref="U7", pin="1")]),
        Net(name="V3", kind="power", endpoints=[Endpoint(ref="U7", pin="2"), Endpoint(ref="U1", pin="1"), Endpoint(ref="C1", pin="1")]),
        Net(name="GND", kind="ground", endpoints=[Endpoint(ref="U7", pin="3")]),
    ]
    ir = IR(project="t", board_mm=(10, 10), components=comps, nets=nets)
    auto = S._power_tree_lines(ir)
    assert any("V5 → U7(AMS1117-3.3) → V3" in line for line in auto)
    assert any(line.startswith("负载：") and "U1" in line and "C1" not in line for line in auto)
    explicit = S._power_tree_lines(ir, {"powerTree": ["电源树：自定义"]})
    assert explicit[0] == "电源树：自定义" and any("GND" in line for line in explicit)


def test_check_wiring_rejects_power_and_long_or_bent():
    from wishboard.ir import Component, Endpoint, IR, Net
    c = [Component(ref="U1", part="p", footprint="f"), Component(ref="R1", part="p", footprint="f")]
    ir = IR(project="t", board_mm=(10, 10), components=c, nets=[
        Net(name="VCC", kind="power", endpoints=[Endpoint(ref="U1", pin="1"), Endpoint(ref="R1", pin="1")]),
        Net(name="SIG", kind="signal", endpoints=[Endpoint(ref="U1", pin="2"), Endpoint(ref="R1", pin="2")]),
    ])
    cfg = {"maxLengthMil": 150, "maxBends": 2, "labelOnlyNets": ["VCC"]}
    ok = R.check_wiring(ir, [{"net": "SIG", "edges": [[(0, 0), (10, 0)], [(10, 0), (10, 20)]], "lengthMil": 30, "bends": 1}], cfg)
    assert ok["ok"] and ok["directWires"] == 1
    bad_pg = R.check_wiring(ir, [{"net": "VCC", "edges": [], "lengthMil": 10, "bends": 0}], cfg)
    assert not bad_pg["ok"] and bad_pg["powerGroundDirect"] == 1
    bad_len = R.check_wiring(ir, [{"net": "SIG", "edges": [], "lengthMil": 200, "bends": 1}], cfg)
    assert not bad_len["ok"] and bad_len["violations"][0]["err"] == "WIRE_TOO_LONG"
    bad_bend = R.check_wiring(ir, [{"net": "SIG", "edges": [], "lengthMil": 50, "bends": 3}], cfg)
    assert not bad_bend["ok"] and bad_bend["violations"][0]["err"] == "TOO_MANY_BENDS"


def test_wire_bends_and_pin_direction():
    from wishboard import schlayout as S
    assert S._wire_bends([((0, 0), (10, 0))]) == 0
    assert S._wire_bends([((0, 0), (10, 0)), ((10, 0), (10, 10))]) == 1
    assert S._wire_bends([((0, 0), (10, 0)), ((10, 0), (10, 10)), ((10, 10), (20, 10))]) == 2
    assert S._wire_bends([((0, 0), (10, 0)), ((10, 0), (10, 10)), ((10, 10), (0, 10)), ((0, 10), (0, 0))]) == 999
    assert S._pin_direction_ok({"x": 0, "y": 0, "side": "right"}, {"x": 100, "y": 0, "side": "left"}) is True
    assert S._pin_direction_ok({"x": 0, "y": 0, "side": "right"}, {"x": 100, "y": 0, "side": "right"}) is False
    assert S._pin_direction_ok({"x": 0, "y": 100, "side": "bottom"}, {"x": 0, "y": 0, "side": "top"}) is True
