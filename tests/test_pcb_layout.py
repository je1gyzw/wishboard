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


def test_experience_suggestions_fill_only_missing_rules(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from wishboard import experience as exp_mod

    store = tmp_path / "pcb.json"
    monkeypatch.setenv("WB_PCB_EXPERIENCE_PATH", str(store))
    case = _write_case(tmp_path)
    refs = [c["ref"] for c in json.loads((case / "ir.json").read_text(encoding="utf-8"))["components"]]
    exp_mod.record_pcb_layout(
        "prev", refs,
        {
            "enabled": True,
            "config": {"cluster": True, "decapNear": True, "clusterMaxParts": 4,
                       "decapGapMil": 55, "decapClearMil": 30, "decapMaxOffsetMil": 200},
            "summary": {"clusters": 2, "nearTargets": 1},
        },
        {"pass": True, "boardMm": [60.0, 40.0], "gapMil": 80, "layoutRules": {"near": {}}},
        path=store,
    )
    plan = L.build_layout_plan(case)
    assert plan["config"]["clusterMaxParts"] == 4
    assert plan["config"]["decapGapMil"] == 55
    assert plan["experience"]["used"] is True
    assert plan["experience"]["sourceCase"] == "prev"
    assert plan["experience"]["applied"]["clusterMaxParts"] == 4
    assert plan["experience"]["applied"]["decapGapMil"] == 55

    sub = tmp_path / "second"
    sub.mkdir()
    explicit_case = _write_case(sub, eda={"layoutRules": {"clusterMaxParts": 9}})
    plan2 = L.build_layout_plan(explicit_case)
    assert plan2["config"]["clusterMaxParts"] == 9      # eda.json 显式配置优先
    assert plan2["config"]["decapGapMil"] == 55         # 未显式配置的键可接受经验建议
    assert "clusterMaxParts" not in plan2["experience"]["applied"]

    monkeypatch.setenv("WB_NO_EXPERIENCE", "1")
    plan3 = L.build_layout_plan(explicit_case)
    assert plan3["experience"]["used"] is False
    assert plan3["config"]["decapGapMil"] == 40


def test_enabled_override_switches_plan_on_and_off(tmp_path: Path) -> None:
    case = _write_case(tmp_path, eda={"layoutRules": {"enabled": False}})
    assert L.build_layout_plan(case)["enabled"] is False
    forced_on = L.build_layout_plan(case, enabled_override=True)
    assert forced_on["enabled"] is True and forced_on["nearTargets"]
    off = tmp_path / "off"
    off.mkdir()
    case2 = _write_case(off)
    forced_off = L.build_layout_plan(case2, enabled_override=False)
    assert forced_off["enabled"] is False and forced_off["clusters"] == []


def test_pcb_run_records_experience_and_respects_disable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from wishboard import experience as exp_mod

    store = tmp_path / "pcb-exp.json"
    monkeypatch.setenv("WB_PCB_EXPERIENCE_PATH", str(store))
    case = _write_case(tmp_path, eda={"layoutRules": {"enabled": True}})
    calls: list[str] = []

    def fake_invoke(session: str, code: str, *, timeout_ms: int = 0) -> dict:
        calls.append(code)
        if "importChanges" in code:
            return {
                "components": 8, "projectId": "p", "pcbUuid": "u", "utilizationPct": 11.5,
                "layoutRules": {"enabled": True, "clusters": 2,
                                "near": {"planned": 2, "placed": 2, "fallback": 0, "items": []}},
            }
        if "startAutoRouting" in code:
            return {"state": "completed", "tracks": 40, "vias": 6, "ratlines": 0}
        return {"drc": 0, "drcByType": {}, "files": {"Gerber.zip": {"saved": True}}}

    monkeypatch.setattr(pcb_mod, "run_invoke", fake_invoke)
    report = pcb_mod.run(case, "session-x", out_dir=tmp_path / "out")
    assert report["pass"] is True
    assert report["experienceRecorded"] is True
    records = exp_mod.list_records(limit=10, path=store)
    assert len(records) == 1
    assert records[0]["case"] == case.name and records[0]["pass"] is True
    assert records[0]["drc"] == 0 and records[0]["tracks"] == 40
    assert records[0]["gapMil"] == pcb_mod.GAP_MIL
    assert records[0]["rules"]["decapNear"] is True

    # --no-layout-rules 对照：不注入规则、不写经验
    calls.clear()
    report2 = pcb_mod.run(case, "session-x", out_dir=tmp_path / "out2", layout_rules=False)
    assert report2["experienceRecorded"] is False
    assert '"enabled": false' in calls[0]
    assert len(exp_mod.list_records(limit=10, path=store)) == 1


def test_cli_pcb_no_layout_rules_and_experience_pcb(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from typer.testing import CliRunner

    from wishboard import cli as cli_mod
    from wishboard import experience as exp_mod

    captured: dict = {}

    def fake_run(*args, **kwargs):
        captured.update({"args": args, **kwargs})
        return {
            "case": "x", "boardMm": [40.0, 30.0], "components": 1, "tracks": 1,
            "vias": 0, "ratlines": 0, "drc": 0, "routeState": "done", "files": {}, "pass": True,
        }

    monkeypatch.setattr(cli_mod, "run_pcb", fake_run)
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["pcb", "cases/x", "--no-layout-rules", "--session", "s"])
    assert res.exit_code == 0, res.output
    assert captured["layout_rules"] is False

    store = tmp_path / "pcb-cli.json"
    monkeypatch.setenv("WB_PCB_EXPERIENCE_PATH", str(store))
    exp_mod.record_pcb_layout(
        "shown-case", ["U1"], {"enabled": True, "config": {}, "summary": {}},
        {"pass": True, "boardMm": [50.0, 40.0], "gapMil": 80,
         "layoutRules": {"near": {"planned": 1, "placed": 1, "fallback": 0}},
         "ratlines": 0, "drc": 0},
        path=store,
    )
    res2 = runner.invoke(cli_mod.app, ["experience", "--kind", "pcb"])
    assert res2.exit_code == 0, res2.output
    assert "PCB 布局经验记忆" in res2.output and "1/1" in res2.output
