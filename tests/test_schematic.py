import json
import re
from pathlib import Path

import pytest

from wishboard import schematic as sch
from wishboard.ir import IR

CASE = Path(__file__).resolve().parents[1] / "cases" / "practice-555"


@pytest.fixture
def isolated_case(tmp_path: Path) -> Path:
    """把案例的 ir.json 复制到临时目录。

    run() 会把报告写进 <case>/out/schematic-report.json，直接传真实案例目录会把仓库里
    已实测的报告覆盖成测试的合成数据（曾经就这么把 82/82 刷成了 81/82）。
    """
    target = tmp_path / "case"
    (target / "out").mkdir(parents=True)
    for name in ("ir.json", "eda.json"):
        source = CASE / name
        if source.exists():
            (target / name).write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    return target


def netlist_json(actual: dict, refs_override: dict | None = None) -> str:
    """把 (ref, pin) -> net 的表拼成 EDA 网表结构。"""
    comps: dict[str, dict] = {}
    for (ref, pin), net in actual.items():
        comp = comps.setdefault(ref, {"props": {"Designator": ref}, "pinInfoMap": {}})
        comp["pinInfoMap"][pin] = {"net": net}
    return json.dumps({"components": comps}, ensure_ascii=False)


def full_actual() -> dict:
    expected, _nc = sch.load_expected(CASE)
    return dict(expected)


def test_load_expected_counts() -> None:
    expected, noconnect = sch.load_expected(CASE)
    assert len(expected) + len(noconnect) == 82
    assert ("SW1", "3") in noconnect and ("J1", "13") in noconnect


def test_diff_all_match() -> None:
    expected, noconnect = sch.load_expected(CASE)
    result = sch.diff_netlist(expected, noconnect, dict(expected))
    assert result["pass"] is True
    assert result["matched"] == result["total"] == 82


def test_diff_detects_missing() -> None:
    expected, noconnect = sch.load_expected(CASE)
    actual = dict(expected)
    key = sorted(expected)[0]
    actual[key] = ""
    result = sch.diff_netlist(expected, noconnect, actual)
    assert result["pass"] is False
    assert result["missing"][0]["ref"] == key[0]
    assert result["missing"][0]["pin"] == key[1]


def test_diff_detects_wrong_and_bad_noconnect() -> None:
    expected, noconnect = sch.load_expected(CASE)
    actual = dict(expected)
    key = sorted(expected)[0]
    actual[key] = "WRONG_NET"
    nc_ref, nc_pin = sorted(noconnect)[0]
    actual[(nc_ref, nc_pin)] = "GND"
    result = sch.diff_netlist(expected, noconnect, actual)
    assert result["wrong"] and result["wrong"][0]["got"] == "WRONG_NET"
    assert result["badNoConnect"] and result["badNoConnect"][0]["ref"] == nc_ref
    assert result["pass"] is False


def test_run_places_only_missing(isolated_case: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    expected, _nc = sch.load_expected(CASE)
    missing_key = sorted(expected)[0]
    state = {"round": 0, "placed_plan": None}

    def fake_invoke(session: str, code: str, *, timeout_ms: int = 0) -> dict:
        if "getNetlist" in code:
            state["round"] += 1
            actual = dict(expected)
            if state["round"] == 1:
                actual[missing_key] = ""
            name = re.search(r"wb-netlist-\d+\.json", code).group(0)
            (tmp_path / name).write_text(netlist_json(actual), encoding="utf-8")
            return {"projectId": "pid", "schematic": "Schematic1", "page": "P1", "saved": True, "file": name}
        if "addNetLabel" in code:
            marker = code.split("const PLAN = ", 1)[1].split(";", 1)[0]
            state["placed_plan"] = json.loads(marker)
            return {"placed": len(state["placed_plan"]), "failed": []}
        raise AssertionError("未预期的 invoke")

    monkeypatch.setattr(sch, "run_invoke", fake_invoke)
    report = sch.run(isolated_case, "session-x", project_dir=tmp_path)
    assert report["placed"] == 1
    assert state["placed_plan"][0]["ref"] == missing_key[0]
    assert state["placed_plan"][0]["pin"] == missing_key[1]
    assert report["pass"] is True


def test_run_verify_only_skips_placing(isolated_case: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    expected, _nc = sch.load_expected(CASE)
    calls = []

    def fake_invoke(session: str, code: str, *, timeout_ms: int = 0) -> dict:
        calls.append(code)
        actual = dict(expected)
        actual[sorted(expected)[0]] = ""
        name = re.search(r"wb-netlist-\d+\.json", code).group(0)
        (tmp_path / name).write_text(netlist_json(actual), encoding="utf-8")
        return {"projectId": "pid", "schematic": "Schematic1", "page": "P1", "saved": True, "file": name}

    monkeypatch.setattr(sch, "run_invoke", fake_invoke)
    report = sch.run(isolated_case, "session-x", project_dir=tmp_path, verify_only=True)
    assert all("addNetLabel" not in c for c in calls)
    assert report["placed"] == 0
    assert report["pass"] is False


def test_place_js_has_wire_fallback() -> None:
    """标签落不上时要退化成带网络名的短线，否则冲突引脚永远连不上。"""
    assert "addNetLabel" in sch.PLACE_JS
    assert "SourcePrimitiveWire.add" in sch.PLACE_JS
