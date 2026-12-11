import pytest
from pydantic import ValidationError

from wishboard.parts import Bom, BomRow, load_prices


def row(ref: str, lcsc: str = "C1", price: float | None = None, qty: int = 1) -> BomRow:
    return BomRow(ref=ref, lcsc=lcsc, name="demo", footprint="R0805", qty=qty, unit_price_cny=price)


def test_lcsc_shape_enforced() -> None:
    with pytest.raises(ValidationError):
        row("R1", lcsc="12345")


def test_duplicate_ref_rejected() -> None:
    with pytest.raises(ValidationError):
        Bom(rows=[row("R1"), row("R1")])


def test_total_price_none_when_price_missing() -> None:
    bom = Bom(rows=[row("R1", "C1", 0.1), row("R2", "C2", None)])
    assert bom.total_price() is None
    assert bom.missing_price() == ["C2"]


def test_with_prices_fills_only_given() -> None:
    bom = Bom(rows=[row("R1", "C1", None), row("R2", "C2", None)]).with_prices({"C1": 0.12})
    assert bom.rows[0].unit_price_cny == 0.12
    assert bom.rows[1].unit_price_cny is None
    assert bom.total_price() is None


def test_total_price_when_complete() -> None:
    bom = Bom(rows=[row("R1", "C1", 0.1, qty=2), row("R2", "C2", 0.5)])
    assert bom.total_price() == pytest.approx(0.7)


def test_load_prices_missing_file_is_empty(tmp_path) -> None:
    assert load_prices(tmp_path / "nope.json") == {}
