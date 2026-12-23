import json

from wishboard import place as P
from wishboard import schlayout as S
from wishboard.ir import Component, IR


def _ir(n: int) -> IR:
    return IR(
        project="spare-test", board_mm=(40.0, 30.0),
        components=[Component(ref=f"R{i}", part="RES", footprint="R0805") for i in range(1, n + 1)],
        nets=[],
    )


def test_spare_pages_auto_scales_for_single_page_large_design(tmp_path) -> None:
    case = tmp_path / "c1"
    case.mkdir()
    assert P.spare_pages_for(case, _ir(10), ["P1"]) == []
    assert P.spare_pages_for(case, _ir(18), ["P1"]) == ["SPARE_1"]
    # 保守预估：38 器件只自动预建 1 个备用页，避免留下大量空页
    assert P.spare_pages_for(case, _ir(38), ["P1"]) == ["SPARE_1"]
    assert P.spare_pages_for(case, _ir(100), ["P1"]) == ["SPARE_1", "SPARE_2"]
    # 多页设计不自动预建
    assert P.spare_pages_for(case, _ir(38), ["P1", "P2", "P3"]) == []


def test_spare_pages_explicit_config_and_no_collision(tmp_path) -> None:
    case = tmp_path / "c2"
    case.mkdir()
    (case / "eda.json").write_text(json.dumps({"sparePages": 3}), encoding="utf-8")
    assert P.spare_pages_for(case, _ir(10), ["P1"]) == ["SPARE_1", "SPARE_2", "SPARE_3"]
    case2 = tmp_path / "c3"
    case2.mkdir()
    (case2 / "schematic.json").write_text(json.dumps({"sparePages": 0}), encoding="utf-8")
    (case2 / "eda.json").write_text(json.dumps({"sparePages": 2}), encoding="utf-8")
    assert P.spare_pages_for(case2, _ir(38), ["P1"]) == ["SPARE_1", "SPARE_2"]


def test_auto_split_js_prefers_spare_pages() -> None:
    assert "SPARE_" in S.AUTO_SPLIT_JS
    assert "reusedSpare" in S.AUTO_SPLIT_JS
    assert "modifySchematicPageName" in S.AUTO_SPLIT_JS
    # 排除已用页名、检查备用页为空，防止改名失败后重复把器件塞进同一页
    assert "__USED__" in S.AUTO_SPLIT_JS
    assert "isUsed" in S.AUTO_SPLIT_JS
    assert "skippedSpares" in S.AUTO_SPLIT_JS
    assert 'getAllPrimitiveId("part")' in S.AUTO_SPLIT_JS
