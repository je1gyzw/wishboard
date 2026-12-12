import pytest
from pydantic import ValidationError

from wishboard.ir import Component, Endpoint, IR, Net
from wishboard.revise import (
    EndpointPatch,
    Locked,
    NetOps,
    NewNet,
    PartChange,
    Revision,
    RevisionError,
    apply_revision,
)


def make_ir() -> IR:
    """VCC -> R1 -> D1 -> GND，另外 R2/D2 一条支路，够用来测改值/锁约束。"""
    return IR(
        project="demo",
        board_mm=(50.0, 40.0),
        components=[
            Component(ref="R1", part="RES-1K", footprint="R0805", value="1k"),
            Component(ref="R2", part="RES-1K", footprint="R0805", value="1k"),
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


def test_value_change_applies_and_asks_for_bom_reverify() -> None:
    ir = make_ir()
    new_ir, impact = apply_revision(ir, Revision(id="REV-01", reason="加大电流", values={"R1": "470R"}))

    assert impact.ok
    assert impact.values == [{"ref": "R1", "from": "1k", "to": "470R"}]
    assert new_ir.components[0].value == "470R"
    assert any("BOM" in line for line in impact.needs_reverify)
    assert impact.nets_changed == []


def test_part_change_replaces_name() -> None:
    ir = make_ir()
    new_ir, impact = apply_revision(
        ir,
        Revision(id="REV-02", reason="换料号", parts={"D1": PartChange(name="LED-GREEN", footprint="LED0805")}),
    )

    assert impact.parts == [{"ref": "D1", "from": "LED-RED", "to": "LED-GREEN"}]
    assert new_ir.components[2].part == "LED-GREEN"


def test_unknown_ref_is_rejected() -> None:
    with pytest.raises(RevisionError, match="没有器件 R9"):
        apply_revision(make_ir(), Revision(id="REV-03", reason="x", values={"R9": "1k"}))


def test_locked_ref_blocks_value_change() -> None:
    ir = make_ir()
    new_ir, impact = apply_revision(
        ir,
        Revision(id="REV-04", reason="x", values={"R1": "470R"}, locked=Locked(refs=["R1"])),
    )

    assert not impact.ok
    assert "locked.refs" in impact.locked_violations[0]
    # 被拦下的改动不落地
    assert new_ir.components[0].value == "1k"


def test_locked_board_blocks_resize() -> None:
    ir = make_ir()
    new_ir, impact = apply_revision(
        ir,
        Revision(id="REV-05", reason="x", board_mm=(60.0, 50.0), locked=Locked(board_mm=True)),
    )

    assert not impact.ok
    assert "板框" in impact.locked_violations[0]
    assert tuple(new_ir.board_mm) == (50.0, 40.0)


def test_board_resize_asks_for_pcb_reverify() -> None:
    ir = make_ir()
    new_ir, impact = apply_revision(ir, Revision(id="REV-06", reason="收薄", board_mm=(50.0, 36.0)))

    assert impact.ok
    assert impact.board == {"from": [50.0, 40.0], "to": [50.0, 36.0]}
    assert tuple(new_ir.board_mm) == (50.0, 36.0)
    assert any("PCB" in line for line in impact.needs_reverify)


def test_locked_net_that_did_not_change_passes() -> None:
    ir = make_ir()
    _, impact = apply_revision(
        ir,
        Revision(id="REV-07", reason="x", values={"R1": "470R"}, locked=Locked(nets=["VCC", "GND"])),
    )

    assert impact.ok
    assert impact.nets_changed == []


def test_locked_net_must_exist() -> None:
    with pytest.raises(RevisionError, match="不存在"):
        apply_revision(
            make_ir(),
            Revision(id="REV-08", reason="x", locked=Locked(nets=["NOPE"])),
        )


def test_no_change_reports_nothing_to_verify() -> None:
    _, impact = apply_revision(make_ir(), Revision(id="REV-09", reason="空改版"))
    assert impact.needs_reverify == ["无：本次改版没有改动参数/型号/器件/板框/网络"]


def test_revision_id_is_required() -> None:
    with pytest.raises(ValidationError):
        Revision(id="   ", reason="x")


def test_car_taillight_revision_chain_replays_to_current_ir() -> None:
    """案例的修订链可重放：REV-01 → REV-02 逐步应用，应当得到当前 ir.json。"""
    from pathlib import Path

    from wishboard.ir import IR
    from wishboard.revise import load_revision

    case = Path(__file__).resolve().parents[1] / "cases" / "car-taillight"
    before1 = case / "revisions" / "REV-01-ir-before.json"
    if not before1.exists():
        pytest.skip("案例改版备份不存在")

    ir = IR.load(before1)
    for name in ("REV-01", "REV-02"):
        ir, impact = apply_revision(ir, load_revision(case / "revisions" / f"{name}.json"))
        assert impact.ok, impact.locked_violations

    current = IR.load(case / "ir.json")

    def endpoints(model: IR) -> dict[str, set[tuple[str, str]]]:
        return {net.name: {(e.ref, e.pin) for e in net.endpoints} for net in model.nets}

    assert ir.components == current.components
    assert tuple(ir.board_mm) == tuple(current.board_mm)
    assert endpoints(ir) == endpoints(current)
    assert ir.stats() == current.stats()
    assert ir.stats()["endpoints"] == 210
