import pytest

from wishboard.ir import Component, DifferentialPair, Endpoint, IR, IrError, Net


def make_ir(**overrides) -> IR:
    """两路并联 LED：VCC -> R -> LED -> GND，电源/地各有两个端点。"""
    base = dict(
        project="demo",
        board_mm=(50.0, 40.0),
        components=[
            Component(ref="R1", part="RES-1K", footprint="R0805"),
            Component(ref="R2", part="RES-1K", footprint="R0805"),
            Component(ref="D1", part="LED-RED", footprint="LED0805"),
            Component(ref="D2", part="LED-RED", footprint="LED0805"),
        ],
        nets=[
            Net(name="VCC", kind="power", endpoints=[Endpoint(ref="R1", pin="1"), Endpoint(ref="R2", pin="1")]),
            Net(name="N1", endpoints=[Endpoint(ref="R1", pin="2"), Endpoint(ref="D1", pin="1")]),
            Net(name="N2", endpoints=[Endpoint(ref="R2", pin="2"), Endpoint(ref="D2", pin="1")]),
            Net(name="GND", kind="ground", endpoints=[Endpoint(ref="D1", pin="2"), Endpoint(ref="D2", pin="2")]),
        ],
    )
    base.update(overrides)
    return IR(**base)


def issue_codes(ir: IR) -> set[str]:
    return {issue.code for issue in ir.check()}


def test_valid_ir_passes() -> None:
    ir = make_ir()
    ir.assert_valid()
    assert ir.stats()["components"] == 4
    assert ir.stats()["endpoints"] == 8
    assert ir.stats()["power_nets"] == 2


def test_duplicate_ref() -> None:
    ir = make_ir(
        components=[
            Component(ref="R1", part="A", footprint="R0805"),
            Component(ref="R1", part="B", footprint="R0805"),
            Component(ref="D1", part="LED-RED", footprint="LED0805"),
            Component(ref="D2", part="LED-RED", footprint="LED0805"),
        ]
    )
    with pytest.raises(IrError) as excinfo:
        ir.assert_valid()
    assert "DUPLICATE_REF" in str(excinfo.value)


def test_unknown_ref_in_net() -> None:
    ir = make_ir(
        nets=[Net(name="NET_X", endpoints=[Endpoint(ref="R9", pin="1"), Endpoint(ref="D1", pin="1")])]
    )
    assert "UNKNOWN_REF" in issue_codes(ir)


def test_single_endpoint_net() -> None:
    ir = make_ir(nets=[Net(name="NET_X", endpoints=[Endpoint(ref="R1", pin="1")])])
    assert "NET_ARITY" in issue_codes(ir)


def test_noconnect_requires_exactly_one_pin() -> None:
    ir = make_ir(
        nets=[
            Net(
                name="NC1",
                kind="noconnect",
                endpoints=[Endpoint(ref="R1", pin="1"), Endpoint(ref="D1", pin="1")],
            )
        ]
    )
    assert "NC_ARITY" in issue_codes(ir)


def test_power_net_needs_two_pins() -> None:
    ir = make_ir(nets=[Net(name="V33", kind="power", endpoints=[Endpoint(ref="R1", pin="1")])])
    assert "POWER_ARITY" in issue_codes(ir)


def test_orphan_component() -> None:
    ir = make_ir(
        components=[
            Component(ref="R1", part="RES-1K", footprint="R0805"),
            Component(ref="R2", part="RES-1K", footprint="R0805"),
            Component(ref="D1", part="LED-RED", footprint="LED0805"),
            Component(ref="D2", part="LED-RED", footprint="LED0805"),
            Component(ref="C1", part="CAP-100N", footprint="C0805"),
        ]
    )
    assert "ORPHAN_COMPONENT" in issue_codes(ir)


def test_duplicate_net_name() -> None:
    ir = make_ir(
        nets=[
            Net(name="A", endpoints=[Endpoint(ref="R1", pin="1"), Endpoint(ref="D1", pin="1")]),
            Net(name="A", endpoints=[Endpoint(ref="R1", pin="2"), Endpoint(ref="D1", pin="2")]),
        ]
    )
    assert "DUPLICATE_NET" in issue_codes(ir)


def test_component_blank_field_rejected() -> None:
    with pytest.raises(Exception):
        Component(ref="R1", part="  ", footprint="R0805")


def test_save_load_roundtrip(tmp_path) -> None:
    ir = make_ir()
    path = ir.save(tmp_path / "ir.json")
    again = IR.load(path)
    assert again.stats() == ir.stats()
    assert again.project == "demo"
    assert again.pins_of("R1") == ["1", "2"]


def test_board_stackup_and_differential_pair_validation() -> None:
    ir = make_ir(
        board_layers=4,
        board_thickness_mm=1.6,
        differential_pairs=[
            DifferentialPair(name="DATA", positive_net="N1", negative_net="N2", impedance_ohm=100.0)
        ],
    )
    ir.assert_valid()
    assert ir.differential_pairs[0].impedance_ohm == 100.0

    bad_layers = make_ir(board_layers=8)
    assert "BOARD_LAYERS" in issue_codes(bad_layers)
    bad_thick = make_ir(board_thickness_mm=0.1)
    assert "BOARD_THICKNESS" in issue_codes(bad_thick)

    missing = make_ir(differential_pairs=[
        DifferentialPair(name="BAD", positive_net="N1", negative_net="NO_SUCH")
    ])
    assert "DIFF_PAIR_UNKNOWN_NET" in issue_codes(missing)

    same = make_ir(differential_pairs=[
        DifferentialPair(name="SAME", positive_net="N1", negative_net="N1")
    ])
    assert "DIFF_PAIR_SAME_NET" in issue_codes(same)

    power = make_ir(differential_pairs=[
        DifferentialPair(name="PWR", positive_net="VCC", negative_net="GND")
    ])
    codes = issue_codes(power)
    assert "DIFF_PAIR_NET_KIND" in codes

    reused = make_ir(differential_pairs=[
        DifferentialPair(name="P1", positive_net="N1", negative_net="N2"),
        DifferentialPair(name="P2", positive_net="N1", negative_net="N2"),
    ])
    assert "DIFF_PAIR_NET_REUSED" in issue_codes(reused)


def test_pin_in_two_nets_is_rejected() -> None:
    """同一引脚出现在两条网络里：单看每条网合法，合起来是矛盾网表。"""
    ir = make_ir(
        nets=[
            Net(name="VCC", kind="power", endpoints=[Endpoint(ref="R1", pin="1"), Endpoint(ref="R2", pin="1")]),
            Net(name="N1", endpoints=[Endpoint(ref="R1", pin="2"), Endpoint(ref="D1", pin="1")]),
            Net(name="N2", endpoints=[Endpoint(ref="R1", pin="2"), Endpoint(ref="D2", pin="1")]),
            Net(name="GND", kind="ground", endpoints=[Endpoint(ref="D1", pin="2"), Endpoint(ref="D2", pin="2")]),
        ]
    )
    codes = issue_codes(ir)
    assert "PIN_IN_MULTIPLE_NETS" in codes
