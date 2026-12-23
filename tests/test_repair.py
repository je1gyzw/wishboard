from wishboard.ir import Component, Endpoint, IR, Net
from wishboard import repair


def base_ir(nets=None):
    return IR(
        project="t", board_mm=(40, 30),
        components=[
            Component(ref="U1", part="TP4056", footprint="ESOP-8"),
            Component(ref="R1", part="RES", footprint="R0805"),
        ],
        nets=nets or [
            Net(name="VCC", kind="power", endpoints=[Endpoint(ref="U1", pin="4"), Endpoint(ref="R1", pin="1")]),
            Net(name="GND", kind="ground", endpoints=[Endpoint(ref="U1", pin="3"), Endpoint(ref="R1", pin="2")]),
        ],
    )


def pins_of(u1_pin9_name="EP"):
    return {
        "U1": [{"number": "3", "name": "GND"}, {"number": "4", "name": "VCC"},
               {"number": "1", "name": "TEMP"}, {"number": "9", "name": u1_pin9_name}],
        "R1": [{"number": "1", "name": ""}, {"number": "2", "name": ""}],
    }


def test_ep_pin_attached_to_gnd():
    fixed, changes, unresolved = repair.repair(base_ir(), pins_of())
    assert unresolved == []
    assert any(c["by"] == "pinName==EP" and c["to"] == ["9"] for c in changes)
    gnd = next(n for n in fixed.nets if n.kind == "ground")
    assert {"3", "2", "9"} <= {e.pin for e in gnd.endpoints}


def test_ep_pin_already_netted_is_untouched():
    ir = base_ir(nets=[
        Net(name="VCC", kind="power", endpoints=[Endpoint(ref="U1", pin="4"), Endpoint(ref="R1", pin="1")]),
        Net(name="GND", kind="ground", endpoints=[Endpoint(ref="U1", pin="3"), Endpoint(ref="R1", pin="2"),
                                                  Endpoint(ref="U1", pin="9")]),
    ])
    _, changes, unresolved = repair.repair(ir, pins_of())
    assert unresolved == []
    assert not any(c["by"] == "pinName==EP" for c in changes)


def test_ep_without_gnd_net_is_unresolved():
    ir = base_ir(nets=[
        Net(name="VCC", kind="power", endpoints=[Endpoint(ref="U1", pin="4"), Endpoint(ref="R1", pin="1")]),
    ])
    _, _, unresolved = repair.repair(ir, pins_of())
    assert any(u["reason"] == "NO_GND_NET" and u["pin"] == "9" for u in unresolved)


def test_non_ep_pin_is_not_touched():
    _, changes, _ = repair.repair(base_ir(), pins_of(u1_pin9_name="SW"))
    assert not any(c["by"] == "pinName==EP" for c in changes)


def test_pins_js_scans_all_schematic_pages():
    assert "for (var pi = 0; pi < pages.length; pi++)" in repair.PINS_JS
    assert "pageName: pages[pi].name" in repair.PINS_JS
