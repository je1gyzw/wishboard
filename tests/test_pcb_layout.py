import json
from pathlib import Path

import pytest

from wishboard import pcb as pcb_mod
from wishboard.ir import Component, Endpoint, IR, Net
from wishboard import pcb_layout as L


def _write_case(tmp_path: Path, *, eda: dict | None = None, schematic: dict | None = None) -> Path:
    case = tmp_path / "layout-case"
    case.mkdir()
    ir = IR(
        project="layout-case",
        board_mm=(60.0, 40.0),
        components=[
            Component(ref="U1", part="MCU", footprint="LQFP-32"),
            Component(ref="U2", part="IC", footprint="SOP-8"),
            Component(ref="J1", part="CONN", footprint="CONN-TH_2P"),
            Component(ref="R1", part="RES", footprint="R0805"),
            Component(ref="R2", part="RES", footprint="R0805"),
            Component(ref="C1", part="CAP", footprint="C0805"),
            Component(ref="C2", part="CAP", footprint="C0805"),
            Component(ref="C3", part="CAP", footprint="C0805"),
        ],
        nets=[
            Net(name="VCC", kind="power", endpoints=[
                Endpoint(ref="U1", pin="1"), Endpoint(ref="U2", pin="1"),
                Endpoint(ref="C1", pin="1"), Endpoint(ref="C2", pin="1"),
            ]),
            Net(name="GND", kind="ground", endpoints=[
                Endpoint(ref="U1", pin="2"), Endpoint(ref="U2", pin="2"),
                Endpoint(ref="C1", pin="2"), Endpoint(ref="C2", pin="2"),
                Endpoint(ref="C3", pin="2"), Endpoint(ref="R2", pin="2"),
            ]),
            Net(name="SIG1", endpoints=[Endpoint(ref="U1", pin="3"), Endpoint(ref="R1", pin="2")]),
            Net(name="SIG2", endpoints=[Endpoint(ref="U1", pin="4"), Endpoint(ref="J1", pin="1")]),
            Net(name="SIG3", endpoints=[Endpoint(ref="U2", pin="3"), Endpoint(ref="R2", pin="1")]),
            Net(name="SIG4", endpoints=[Endpoint(ref="U2", pin="4"), Endpoint(ref="C3", pin="1")]),
        ],
    )
    ir.assert_valid()
    ir.save(case / "ir.json")
    if eda is not None:
        (case / "eda.json").write_text(json.dumps(eda, ensure_ascii=False, indent=2), encoding="utf-8")
    if schematic is not None:
        (case / "schematic.json").write_text(json.dumps(schematic, ensure_ascii=False, indent=2), encoding="utf-8")
    return case


def _cluster_of(plan: dict) -> dict[str, list[str]]:
    return {ref: cluster["refs"] for cluster in plan["clusters"] for ref in cluster["refs"]}


def test_default_plan_clusters_by_signal_nets_and_targets_decap(tmp_path: Path) -> None:
    case = _write_case(tmp_path)
    plan = L.build_layout_plan(case)
    assert plan["enabled"] is True
    refs = [comp["ref"] for comp in json.loads((case / "ir.json").read_text(encoding="utf-8"))["components"]]
    assert sorted(plan["clusterOrder"]) == sorted(refs)
    assert plan["summary"]["clusters"] >= 2
    owner = _cluster_of(plan)
    # U1 与经由信号网相连的 R1/J1 同簇；U2 与 R2/C3 同簇
    assert "R1" in owner["U1"] and "J1" in owner["U1"]
    assert "R2" in owner["U2"] and "C3" in owner["U2"]
    assert owner["U1"] != owner["U2"]
    # 去耦电容 C1/C2 自动分配并挪到目标簇；C3 有信号连接不算纯去耦
    assert plan["nearTargets"].get("C1") in {"U1", "U2"}
    assert plan["nearTargets"].get("C2") in {"U1", "U2"}
    assert plan["nearTargets"]["C1"] != plan["nearTargets"]["C2"]
    assert "C3" not in plan["nearTargets"]
    assert owner["C1"] == owner[plan["nearTargets"]["C1"]]
    assert owner["C2"] == owner[plan["nearTargets"]["C2"]]


def test_explicit_near_config_and_schematic_overrides(tmp_path: Path) -> None:
    case = _write_case(
        tmp_path,
        eda={"layoutRules": {"decapTargets": {"C1": "U2"}}},
        schematic={"near": {"C2": {"target": "U1"}, "R1": {"target": "U2"}}},
    )
    plan = L.build_layout_plan(case)
    assert plan["nearTargets"]["C1"] == "U2"      # eda layoutRules 显式目标优先
    assert plan["nearTargets"]["C2"] == "U1"      # schematic near 覆盖自动推断
    assert plan["nearTargets"]["R1"] == "U2"      # 非电容的 near 规则同样生效
    owner = _cluster_of(plan)
    assert owner["C1"] == owner["U2"]
    assert owner["C2"] == owner["U1"]
    assert owner["R1"] == owner["U2"]


def test_disabled_rules_return_safe_empty_plan(tmp_path: Path) -> None:
    case = _write_case(tmp_path, eda={"layoutRules": {"enabled": False}})
    plan = L.build_layout_plan(case)
    assert plan["enabled"] is False
    assert plan["clusters"] == [] and plan["nearTargets"] == {}
    code = pcb_mod._prepare_js((60.0, 40.0), layout_plan=plan)
    assert "__LAYOUT_PLAN__" not in code
    assert '"enabled": false' in code


def test_prepare_js_embeds_layout_plan_and_removes_placeholders(tmp_path: Path) -> None:
    case = _write_case(tmp_path)
    plan = L.build_layout_plan(case)
    code = pcb_mod._prepare_js((60.0, 40.0), layout_plan=plan)
    assert "__LAYOUT_PLAN__" not in code
    assert "NEAR_TARGETS" in code and "centers" in code
    assert '"nearTargets"' in code
    assert '"C1"' in code and '"U1"' in code
    assert '"clusterOrder"' in code
    assert "__EDGE_REFS__" not in code and "__BOARD_W__" not in code


def test_rules_are_configurable_and_clamped(tmp_path: Path) -> None:
    case = _write_case(tmp_path, eda={"layoutRules": {
        "cluster": False, "clusterMaxParts": 1, "decapGapMil": "bad", "decapMaxOffsetMil": -5,
    }})
    rules = L.load_rules(case)
    assert rules["cluster"] is False
    assert rules["clusterMaxParts"] == 2
    assert rules["decapGapMil"] == 40
    assert rules["decapMaxOffsetMil"] == 0
    plan = L.build_layout_plan(case)
    assert plan["clusters"] == [] and plan["clusterOrder"] == []
    assert plan["nearTargets"]  # 仍保留去耦目标


def test_pcb_run_reports_layout_rules(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    case = _write_case(tmp_path)
    calls: list[str] = []

    def fake_invoke(session: str, code: str, *, timeout_ms: int = 0) -> dict:
        calls.append(code)
        if "importChanges" in code:
            return {
                "components": 8, "projectId": "p", "pcbUuid": "u",
                "layoutRules": {"enabled": True, "clusters": 2,
                                "near": {"planned": 2, "placed": 2, "fallback": 0, "items": []}},
            }
        if "startAutoRouting" in code:
            return {"state": "completed", "tracks": 50, "vias": 8, "ratlines": 0}
        return {"drc": 0, "drcByType": {}, "files": {"Gerber.zip": {"saved": True}}}

    monkeypatch.setattr(pcb_mod, "run_invoke", fake_invoke)
    report = pcb_mod.run(case, "session-x", out_dir=tmp_path / "out")
    assert report["pass"] is True
    assert report["layoutPlan"]["nearTargets"] == 2
    assert report["layoutRules"]["near"]["placed"] == 2
    assert '"nearTargets"' in calls[0]
    written = json.loads((case / "out" / "pcb-report.json").read_text(encoding="utf-8"))
    assert written["layoutRules"]["enabled"] is True
