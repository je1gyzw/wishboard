import json
from pathlib import Path

from wishboard import schlayout as S


def test_persist_split_state_writes_schematic_and_pages(tmp_path: Path) -> None:
    raw = {
        "titleBlock": {"version": "V1.0"},
        "modules": [{"name": "M1", "page": "P2"}, {"name": "M2", "page": "P1"}],
        "pages": [{"page": "P1"}, {"page": "P2"}],
    }
    pages = {"U1": "P2", "U2": "P1"}
    S._persist_split_state(tmp_path, raw, pages)
    assert json.loads((tmp_path / "schematic.json").read_text(encoding="utf-8")) == raw
    assert json.loads((tmp_path / "pages.json").read_text(encoding="utf-8")) == pages


def test_auto_split_js_has_bounded_waits() -> None:
    # 自动拆页单次轮询与调用预算，避免真实 EDA 上再次出现 180s 超时
    assert "i < 30" in S.AUTO_SPLIT_JS and "sleep(300)" in S.AUTO_SPLIT_JS
    assert "sleep(1600)" not in S.AUTO_SPLIT_JS


def test_plan_fits_sheet_rejects_overflow() -> None:
    ok_plan = {"blocks": [{"x": 40, "y": 40, "w": 400, "h": 300}]}
    assert S._plan_fits_sheet(ok_plan) is True
    assert S._plan_fits_sheet({"blocks": [{"x": 1100, "y": 40, "w": 200, "h": 100}]}) is False
    assert S._plan_fits_sheet({"blocks": [{"x": 40, "y": 700, "w": 200, "h": 200}]}) is False
    assert S._plan_fits_sheet({"blocks": []}) is False
    assert S._plan_fits_sheet(None) is False


def test_fallback_message_points_to_auto_pagination() -> None:
    src = Path(S.__file__).read_text(encoding="utf-8")
    assert "分页尚未实现" not in src
    assert "WB_NO_AUTO_PAGINATE" in src
