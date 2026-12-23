import json
from pathlib import Path

from wishboard import experience as exp


def _mods():
    return [{"name": "M1", "refs": ["U1", "C1"], "flow": 1},
            {"name": "M2", "refs": ["U2", "C2"], "flow": 2}]


def test_record_and_suggest_caps(tmp_path: Path):
    store = tmp_path / "exp.json"
    plan = {"planner": "connections", "gap": 34.0, "cols": 2, "caps": {"M1": 420.0, "M2": 320.0}}
    rep = {"pass": True, "near": {"passed": 2, "total": 2}, "wiresPlanned": 3, "wiresCreated": 3}
    exp.record_layout("case", "P1", _mods(), plan, rep, path=store)
    assert store.exists()
    seeds = exp.suggest_caps(_mods(), path=store)
    assert seeds == {"M1": 420.0, "M2": 320.0}
    # 不相似页面不应拿到种子
    assert exp.suggest_caps([{"name": "X", "refs": ["U9", "R9"]}], path=store) == {}


def test_failed_records_are_not_used_as_seed(tmp_path: Path):
    store = tmp_path / "exp.json"
    plan = {"planner": "connections", "gap": 60.0, "cols": 2, "caps": {"M1": 520.0}}
    exp.record_layout("case", "P1", _mods(), plan, {"pass": False}, path=store)
    assert exp.suggest_caps(_mods(), path=store) == {}
    assert exp.find_similar(["U1", "C1"], path=store)[0]["pass"] is False
    assert exp.find_similar(["U1", "C1"], only_pass=True, path=store) == []


def test_corrupt_store_and_limit(tmp_path: Path):
    store = tmp_path / "exp.json"
    store.write_text("not json", encoding="utf-8")
    assert exp.load(store)["records"] == []
    for i in range(3):
        exp.record_layout("case", f"P{i}", _mods(), {"gap": i, "cols": 1, "caps": {}, "planner": "connections"},
                          {"pass": True}, path=store)
    recs = exp.list_records(limit=10, path=store)
    assert len(recs) == 3 and recs[0]["page"] == "P2"
    data = json.loads(store.read_text(encoding="utf-8"))
    assert data["version"] == 1


def test_record_and_suggest_pcb_rules(tmp_path: Path, monkeypatch) -> None:
    store = tmp_path / "pcb.json"
    refs = ["U1", "C1", "U2"]
    plan = {
        "enabled": True,
        "config": {
            "cluster": True, "decapNear": True, "clusterMaxParts": 6,
            "decapGapMil": 55, "decapClearMil": 30, "decapMaxOffsetMil": 200,
        },
        "summary": {"clusters": 2, "nearTargets": 1},
    }
    report = {
        "boardMm": [60.0, 40.0], "gapMil": 80,
        "layoutRules": {"near": {"planned": 1, "placed": 1, "fallback": 0}},
        "components": 3, "utilizationPct": 12.5, "tracks": 20, "vias": 4,
        "ratlines": 0, "drc": 0, "pass": True,
    }
    rec = exp.record_pcb_layout("case", refs, plan, report, path=store)
    assert store.exists()
    assert rec["kind"] == "pcb" and rec["rules"]["decapGapMil"] == 55
    sug = exp.suggest_pcb_rules(refs, path=store)
    assert sug["sourceCase"] == "case" and sug["gapMil"] == 80
    assert sug["rules"]["clusterMaxParts"] == 6 and sug["rules"]["decapGapMil"] == 55
    # 失败记录不作为推荐来源
    exp.record_pcb_layout("bad", refs, plan, {**report, "pass": False}, path=store)
    assert exp.suggest_pcb_rules(refs, path=store)["sourceCase"] == "case"
    assert exp.suggest_pcb_rules(["X9"], path=store) == {}
    assert exp.list_records(limit=5, path=store)[0]["case"] == "bad"

    monkeypatch.setenv("WB_PCB_EXPERIENCE_PATH", str(store))
    assert exp.default_pcb_path() == store
