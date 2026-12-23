"""经验循环记忆：记录每次排版成功/失败参数，下次规划前按相似度取候选种子。

只保存设计元数据（位号集合、模块名、gap/cols/caps、pass、near 统计），
不保存密钥、不写工程文件；存储路径可用环境变量 WB_EXPERIENCE_PATH 覆盖（单测用）。
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

MAX_RECORDS = 500


def default_path() -> Path:
    override = os.environ.get("WB_EXPERIENCE_PATH")
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[2] / "experience" / "layout.json"


def default_pcb_path() -> Path:
    override = os.environ.get("WB_PCB_EXPERIENCE_PATH")
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[2] / "experience" / "pcb.json"


def load(path: str | Path | None = None) -> dict:
    p = Path(path) if path is not None else default_path()
    if not p.exists():
        return {"version": 1, "records": []}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {"version": 1, "records": []}
    if not isinstance(data, dict) or not isinstance(data.get("records"), list):
        return {"version": 1, "records": []}
    return data


def save(data: dict, path: str | Path | None = None) -> Path:
    p = Path(path) if path is not None else default_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    records = data.get("records") or []
    data["records"] = records[-MAX_RECORDS:]
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return p


def _refs_of(modules: list[dict]) -> list[str]:
    return sorted({str(r) for m in modules for r in (m.get("refs") or [])})


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a and not b:
        return 0.0
    return len(a & b) / max(len(a | b), 1)


def record_layout(case_name: str, page: str, modules: list[dict], plan: dict, page_report: dict,
                  path: str | Path | None = None) -> dict:
    refs = _refs_of(modules)
    mods_meta = [{"name": str(m.get("name") or ""), "refs": sorted(str(r) for r in (m.get("refs") or [])),
                  "flow": m.get("flow"), "domain": m.get("domain", "")} for m in modules]
    near = page_report.get("near") or {}
    rec = {
        "case": case_name, "page": page, "refs": refs, "modules": mods_meta,
        "planner": plan.get("planner", "connections"), "gap": plan.get("gap"), "cols": plan.get("cols"),
        "caps": {str(k): v for k, v in (plan.get("caps") or {}).items()},
        "pass": bool(page_report.get("pass")), "near": {"passed": near.get("passed"), "total": near.get("total")},
        "wiresPlanned": page_report.get("wiresPlanned"), "wiresCreated": page_report.get("wiresCreated"),
        "recordedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    data = load(path)
    data["records"].append(rec)
    save(data, path)
    return rec


def find_similar(refs: list[str] | set[str], *, top: int = 5, only_pass: bool = False,
                 path: str | Path | None = None) -> list[dict]:
    target = {str(r) for r in refs}
    scored = []
    for idx, rec in enumerate(load(path).get("records") or []):
        if only_pass and not rec.get("pass"):
            continue
        sim = _jaccard(target, set(rec.get("refs") or []))
        scored.append((sim, idx, rec))
    scored.sort(key=lambda item: (-item[0], -item[1]))
    out = []
    for sim, _idx, rec in scored[:top]:
        if sim <= 0:
            continue
        item = dict(rec)
        item["similarity"] = round(sim, 3)
        out.append(item)
    return out


def suggest_caps(modules: list[dict], *, min_similarity: float = 0.5,
                 path: str | Path | None = None) -> dict[str, float]:
    """返回 {模块名: 上次成功使用的 cap 宽}，按相似度最高的通过记录给出。"""
    refs = _refs_of(modules)
    if not refs:
        return {}
    hits = find_similar(refs, top=5, only_pass=True, path=path)
    if not hits or float(hits[0].get("similarity", 0)) < min_similarity:
        return {}
    best = hits[0]
    caps = best.get("caps") or {}
    cur_names = {str(m.get("name") or "") for m in modules}
    out: dict[str, float] = {}
    for name, cap in caps.items():
        if name in cur_names:
            try:
                out[name] = float(cap)
            except (TypeError, ValueError):
                continue
    return out


def record_pcb_layout(
    case_name: str,
    refs: list[str] | set[str],
    layout_plan: dict,
    pcb_report: dict,
    *,
    path: str | Path | None = None,
) -> dict:
    """记录一次 PCB 布局结果（规则参数 + 回传的 near 统计 + 走线/DRC 指标）。"""
    plan = layout_plan or {}
    report = pcb_report or {}
    rules = plan.get("config") or {}
    layout_rules = report.get("layoutRules") or {}
    near = layout_rules.get("near") if isinstance(layout_rules.get("near"), dict) else {}
    separation = layout_rules.get("separation") if isinstance(layout_rules.get("separation"), dict) else {}
    rec = {
        "kind": "pcb",
        "case": case_name,
        "refs": sorted({str(r) for r in (refs or [])}),
        "boardMm": report.get("boardMm"),
        "gapMil": report.get("gapMil"),
        "rules": {
            "enabled": bool(plan.get("enabled")),
            "cluster": bool(rules.get("cluster", True)),
            "decapNear": bool(rules.get("decapNear", True)),
            "clusterMaxParts": rules.get("clusterMaxParts"),
            "decapGapMil": rules.get("decapGapMil"),
            "decapClearMil": rules.get("decapClearMil"),
            "decapMaxOffsetMil": rules.get("decapMaxOffsetMil"),
            "autoEdgeConnectors": rules.get("autoEdgeConnectors"),
            "thermalMinDistanceMil": rules.get("thermalMinDistanceMil"),
        },
        "clusters": (plan.get("summary") or {}).get("clusters"),
        "nearTargets": (plan.get("summary") or {}).get("nearTargets"),
        "near": {
            "planned": near.get("planned"),
            "placed": near.get("placed"),
            "fallback": near.get("fallback"),
        },
        "separation": {
            "planned": separation.get("planned"),
            "moved": separation.get("moved"),
            "fallback": separation.get("fallback"),
        },
        "components": report.get("components"),
        "utilizationPct": report.get("utilizationPct"),
        "tracks": report.get("tracks"),
        "vias": report.get("vias"),
        "ratlines": report.get("ratlines"),
        "drc": report.get("drc"),
        "pass": bool(report.get("pass")),
        "recordedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    store = Path(path) if path is not None else default_pcb_path()
    data = load(store)
    data.setdefault("kind", "pcb")
    data["records"].append(rec)
    save(data, store)
    return rec


def suggest_pcb_rules(
    refs: list[str] | set[str],
    *,
    top: int = 5,
    min_similarity: float = 0.5,
    path: str | Path | None = None,
) -> dict:
    """按相似案例的通过记录推荐布局规则参数；无相似记录返回空 dict。"""
    target = {str(r) for r in (refs or [])}
    if not target:
        return {}
    store = Path(path) if path is not None else default_pcb_path()
    hits = find_similar(target, top=top, only_pass=True, path=store)
    if not hits or float(hits[0].get("similarity", 0)) < min_similarity:
        return {}
    best = hits[0]
    rules = best.get("rules") if isinstance(best.get("rules"), dict) else {}
    picked_rules = {
        key: rules[key]
        for key in ("cluster", "decapNear", "clusterMaxParts", "decapGapMil", "decapClearMil",
                    "decapMaxOffsetMil", "autoEdgeConnectors", "thermalMinDistanceMil")
        if rules.get(key) is not None
    }
    return {
        "sourceCase": best.get("case"),
        "similarity": best.get("similarity"),
        "gapMil": best.get("gapMil"),
        "boardMm": best.get("boardMm"),
        "rules": picked_rules,
        "stats": {
            key: best.get(key)
            for key in ("tracks", "vias", "ratlines", "drc", "utilizationPct")
        },
    }


def list_records(*, limit: int = 20, path: str | Path | None = None) -> list[dict]:
    recs = load(path).get("records") or []
    return list(reversed(recs[-max(1, int(limit)):]))
