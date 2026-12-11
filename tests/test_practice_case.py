from pathlib import Path

from wishboard.ir import IR
from wishboard.parts import Bom
from wishboard.spec import WishSpec

CASE = Path(__file__).resolve().parents[1] / "cases" / "practice-555"


def test_ir_is_structurally_valid() -> None:
    ir = IR.load(CASE / "ir.json")
    assert ir.check() == []
    stats = ir.stats()
    assert stats["components"] == 27
    assert stats["nets"] == 20
    assert stats["power_nets"] == 4


def test_每颗器件都接到网络() -> None:
    ir = IR.load(CASE / "ir.json")
    connected = {e.ref for net in ir.nets for e in net.endpoints}
    assert connected == {c.ref for c in ir.components}


def test_spec_has_acceptance() -> None:
    spec = WishSpec.load(CASE / "spec.json")
    assert spec.complete is True
    assert {item.id for item in spec.acceptance} >= {"A1", "A5"}


def test_bom_covers_every_component() -> None:
    bom = Bom.load(CASE / "parts.json")
    ir = IR.load(CASE / "ir.json")
    assert bom.refs == {c.ref for c in ir.components}
