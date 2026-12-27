"""Agent 回归矩阵指标：从各案例报告提取自动化率、DRC 收敛与人工介入面。"""

from __future__ import annotations

import json
from pathlib import Path

from . import review as review_mod
from .ir import IR


def _load(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def collect_case(case_dir: str | Path) -> dict:
    case = Path(case_dir).resolve()
    verify = _load(case / "out" / "verify-report.json")
    pcb = _load(case / "out" / "pcb-report.json")
    eda = _load(case / "eda.json")
    ir = None
    if (case / "ir.json").exists():
        try:
            ir = IR.load(case / "ir.json")
        except Exception:  # noqa: BLE001
            ir = None
    review = _load(case / "out" / "review-report.json")
    if not review:
        try:
            review = review_mod.review_case(case, write=False)
        except Exception:  # noqa: BLE001
            review = {}
    fixed_refs = len(eda.get("fixedPlacement") or {}) if isinstance(eda.get("fixedPlacement"), dict) else 0
    ir_edge_refs = sum(1 for c in (ir.components if ir else []) if getattr(c, "edge", None))
    layout_rules = eda.get("layoutRules") if isinstance(eda.get("layoutRules"), dict) else {}
    auto_edge = bool(layout_rules.get("autoEdgeLayout"))
    precheck = pcb.get("layoutPrecheck") if isinstance(pcb.get("layoutPrecheck"), dict) else None
    summary = verify.get("summary") if isinstance(verify.get("summary"), dict) else {}
    rev_summary = review.get("summary") if isinstance(review.get("summary"), dict) else {}
    watch = pcb.get("routeWatchdog") if isinstance(pcb.get("routeWatchdog"), dict) else {}
    return {
        "case": case.name,
        "verifyPass": bool(verify.get("pass")),
        "verifyPassed": summary.get("passed"),
        "verifyTotal": summary.get("total"),
        "pcbPass": bool(pcb.get("pass")),
        "drc": pcb.get("drc"),
        "ratlines": pcb.get("ratlines"),
        "tracks": pcb.get("tracks"),
        "vias": pcb.get("vias"),
        "routeState": pcb.get("routeState"),
        "routeWatchdog": watch,
        "autoEdgeLayout": auto_edge,
        "irEdgeRefs": ir_edge_refs,
        "fixedPlacementRefs": fixed_refs,
        "mountingHoles": len(pcb.get("mountingHoles") or []),
        "layoutPrecheckOk": (precheck.get("ok") if precheck is not None else None),
        "reviewBlockers": rev_summary.get("blockers"),
        "reviewWarnings": rev_summary.get("warnings"),
        "reviewAutoFixable": rev_summary.get("autoFixable"),
        "reviewNeedsUserDecision": rev_summary.get("needsUserDecision"),
        "automation": {
            "usesFixedPlacement": fixed_refs > 0,
            "usesIrEdgeHints": ir_edge_refs > 0,
            "usesAutoEdgeLayout": auto_edge,
            "manualHintCount": fixed_refs,
        },
    }


def collect_matrix(cases_root: str | Path) -> dict:
    root = Path(cases_root).resolve()
    rows = []
    if root.exists():
        for child in sorted(root.iterdir()):
            if child.is_dir() and (child / "ir.json").exists():
                rows.append(collect_case(child))
    total = len(rows)
    verify_ok = sum(1 for r in rows if r["verifyPass"])
    drc_zero = sum(1 for r in rows if r["drc"] == 0 and r["ratlines"] == 0)
    auto_cases = sum(1 for r in rows if r["autoEdgeLayout"] or r["irEdgeRefs"] > 0)
    no_manual = sum(1 for r in rows if r["fixedPlacementRefs"] == 0)
    return {
        "casesRoot": str(root),
        "summary": {
            "cases": total,
            "verifyPass": verify_ok,
            "drcZero": drc_zero,
            "autoLayoutDriven": auto_cases,
            "noFixedPlacement": no_manual,
        },
        "cases": rows,
    }
