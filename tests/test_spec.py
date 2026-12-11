import pytest
from pydantic import ValidationError

from wishboard.spec import Acceptance, WishSpec


def test_incomplete_when_missing() -> None:
    spec = WishSpec(title="小夜灯", summary="USB 供电的小夜灯", missing=["供电电压"])
    assert spec.complete is False


def test_complete_with_acceptance() -> None:
    spec = WishSpec(
        title="小夜灯",
        summary="USB 供电的小夜灯",
        acceptance=[Acceptance(id="A1", statement="插上 USB-C 能亮")],
    )
    assert spec.complete is True


def test_acceptance_id_must_start_with_a() -> None:
    with pytest.raises(ValidationError):
        Acceptance(id="R1", statement="亮度分三档")


def test_duplicate_acceptance_id_rejected() -> None:
    with pytest.raises(ValidationError):
        WishSpec(
            title="t",
            summary="s",
            acceptance=[Acceptance(id="A1", statement="x"), Acceptance(id="A1", statement="y")],
        )


def test_board_must_be_positive() -> None:
    with pytest.raises(ValidationError):
        WishSpec(title="t", summary="s", board_mm=(0, 10))


def test_save_load_roundtrip(tmp_path) -> None:
    spec = WishSpec(title="t", summary="s", board_mm=(50, 40), interfaces=["USB-C"])
    path = spec.save(tmp_path / "spec.json")
    assert WishSpec.load(path).board_mm == (50, 40)
