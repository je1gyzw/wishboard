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
