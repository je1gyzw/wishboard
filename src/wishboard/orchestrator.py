"""统一编排：一条命令把 plan -> map -> group -> place -> repair -> layout -> schematic -> pcb -> verify 串起来。

设计原则：
- 复用各阶段已有函数，不复制 EDA 逻辑；
- 支持断点续跑：显式 --from/--to，或自动按当前案例产物决定从哪一步开始；
- 已有设计工程的案例自动跳过 place，避免 place 的 createProject 新建重复工程；
- 阶段失败即停，写出 out/run-report.json（失败阶段、错误、下一步动作），
  不把失败伪装成通过；verify 阶段复用统一验收模块。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from . import grouping as grouping_mod
from . import mapping as mapping_mod
from . import place as place_mod
from . import repair as repair_mod
from . import schlayout as schlayout_mod
from . import session as session_mod
from . import spec_agent
from .ir import IR
from .pcb import _declared_project
from .pcb import run as run_pcb
from .schematic import run as run_schematic
from .verify import verify_case

STAGES = ("plan", "map", "group", "place", "repair", "layout", "schematic", "pcb", "verify")

STAGE_ACTIONS = {
    "plan": [
        "检查 .env 中的模型配置/网络后重试 --from plan；或手写 spec.json/ir.json 后从 --from map 继续",
    ],
    "map": [
        "查看 devices.json 的 unmatched 候选，调整 IR 器件名或封装后重试 --from map",
        "确认 EDA 会话可执行库检索（或传入 --session）",
    ],
    "group": [
        "检查 ir.json 网络是否合法后重试 --from group",
    ],
    "place": [
        "查看 out/place-report.json 的 failed 列表",
        "确认嘉立创EDA 专业版会话可编辑；注意 place 会新建工程，重试前先确认是否需要清理旧工程",
    ],
    "repair": [
        "查看 out/repair-report.json 的 unresolved，修正 IR 引脚号或器件引脚名后重试 --from repair",
        "确认 --session 对应的工程已打开且包含本案例器件",
    ],
    "layout": [
        "查看 out/schlayout-report.json 中失败的页与规则",
        "简化模块或调整 schematic.json 后重试 --from layout",
    ],
    "schematic": [
        "查看 out/schematic-report.json 的 missing/wrong/badNoConnect",
        "确认工程已在客户端打开并保存后重试 --from schematic",
    ],
    "pcb": [
        "查看 out/pcb-report.json 的 drcByType 与 ratlines",
        "可尝试增大 --board 或调整 eda.json 的 gapMil/edgeRefs 后重试 --from pcb",
    ],
    "verify": [],
}


def _stage_index(name: str) -> int:
    try:
        return STAGES.index(name)
    except ValueError as exc:
        raise ValueError(f"未知阶段 {name!r}，可选：{' / '.join(STAGES)}") from exc


def _mapping_complete(case: Path) -> bool:
    dev_path = case / "devices.json"
    ir_path = case / "ir.json"
    if not dev_path.exists() or not ir_path.exists():
        return False
    try:
        ir = IR.load(ir_path)
        raw = json.loads(dev_path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - 解析失败按未完成处理，交给 map 阶段重跑
        return False
    devices = raw.get("devices") if isinstance(raw, dict) else raw
    if not isinstance(devices, list):
        return False
    mapped = {
        str(item.get("ref")) for item in devices
        if isinstance(item, dict) and item.get("ref") and item.get("device")
    }
    return {comp.ref for comp in ir.components} <= mapped


def _project_ready(case: Path) -> bool:
    try:
        project_dir = _declared_project(case)
    except Exception:  # noqa: BLE001
        return False
    if project_dir is None or not project_dir.exists():
        return False
    return any(project_dir.glob("*.eprj3"))


def _auto_stages(case: Path, wish: str | None, end: str) -> list[str]:
    stages: list[str] = []
    ir_exists = (case / "ir.json").exists()
    if wish and not ir_exists:
        stages.append("plan")
        ir_exists = True
    if not ir_exists:
        raise ValueError("案例缺少 ir.json：请提供需求文本让 run 从 plan 开始，或先运行 wishboard plan")
    if not _mapping_complete(case):
        stages.append("map")
    if not (case / "modules.json").exists():
        stages.append("group")
    if not _project_ready(case):
        stages.append("place")
    stages.extend(["repair", "layout", "schematic", "pcb", "verify"])
    end_idx = _stage_index(end)
    stages = [name for name in stages if _stage_index(name) <= end_idx]
    if not stages:
        raise ValueError(f"当前案例状态没有需要执行到 {end} 的阶段；如需重跑请用 --from 指定起始阶段")
    return stages


def _planned_stages(case: Path, wish: str | None, start: str | None, end: str) -> tuple[str, list[str]]:
    end_idx = _stage_index(end)
    if start is None:
        stages = _auto_stages(case, wish, end)
        return stages[0], stages

    start_idx = _stage_index(start)
    if start_idx > end_idx:
        raise ValueError(f"--from {start} 在 --to {end} 之后，无法执行")
    stages = list(STAGES[start_idx:end_idx + 1])
    # 已有设计工程时，除显式 --from place 外跳过 place，避免 createProject 重复建工程。
    if start != "place" and "place" in stages and _project_ready(case):
        stages.remove("place")
    if not stages:
        raise ValueError(f"从 {start} 到 {end} 没有可执行阶段")
    return start, stages


def _ensure_session(case: Path, session: str | None, *, for_place: bool = False) -> str:
    if session:
        return session
    if for_place:
        return session_mod.resolve(None)
    return session_mod.resolve(None, _declared_project(case))


def _execute_stage(name: str, case: Path, state: dict[str, Any]) -> tuple[bool, dict, str, list[str]]:
    """执行单个阶段，返回 (ok, summary, error, next_actions_override)。异常由调用方捕获。"""
    session = state.get("session")

    if name == "plan":
        wish = state.get("wish")
        if not wish:
            return False, {}, "缺少需求文本：--from plan 需要提供一句话需求", list(STAGE_ACTIONS["plan"])
        report = spec_agent.plan(wish, client=state.get("client"), out_dir=str(case))
        summary = {key: report.get(key) for key in ("title", "model", "missing", "acceptance", "specRetries", "irRetries", "stats")}
        return True, summary, "", []

    if name == "map":
        session = _ensure_session(case, session, for_place=True)
        state["session"] = session
        ir = IR.load(case / "ir.json")
        results, summary = mapping_mod.resolve(ir, session=session, limit=5)
        mapping_mod.save(results, summary, case / "devices.json")
        ok = bool(summary.get("pass"))
        compact = {
            "parts": summary.get("parts"),
            "components": summary.get("components"),
            "matched": summary.get("matched"),
            "unmatched": len(summary.get("unmatched") or []),
            "warnings": len(summary.get("warnings") or []),
        }
        error = "" if ok else f"存在 {compact['unmatched']} 个未匹配器件"
        return ok, compact, error, [] if ok else list(STAGE_ACTIONS["map"])

    if name == "group":
        ir = IR.load(case / "ir.json")
        modules = grouping_mod.build(ir)
        payload = {
            "case": case.name,
            "modules": [m.as_dict() for m in modules],
            "order": grouping_mod.order_refs(modules),
        }
        (case / "modules.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return True, {"modules": len(payload["modules"])}, "", []

    if name == "place":
        session = _ensure_session(case, session, for_place=True)
        state["session"] = session
        report = place_mod.place(case, session, cols=state.get("cols", 6))
        new_session = report.get("session") or session
        state["session"] = new_session
        ok = bool(report.get("pass"))
        summary = {
            "projectName": report.get("projectName"),
            "placed": report.get("placed"),
            "failed": len(report.get("failed") or []),
            "session": new_session,
            "relocate": report.get("relocate"),
        }
        error = "" if ok else f"摆放失败 {summary['failed']} 个器件"
        return ok, summary, error, [] if ok else list(STAGE_ACTIONS["place"])

    if name == "repair":
        session = _ensure_session(case, session)
        state["session"] = session
        report = repair_mod.run(case, session)
        ok = bool(report.get("pass"))
        summary = {
            "refs": report.get("refs"),
            "changes": len(report.get("changes") or []),
            "unresolved": len(report.get("unresolved") or []),
            "stats": report.get("stats"),
        }
        error = "" if ok else f"有 {summary['unresolved']} 个引脚未解析"
        return ok, summary, error, [] if ok else list(STAGE_ACTIONS["repair"])

    if name == "layout":
        session = _ensure_session(case, session)
        state["session"] = session
        report = schlayout_mod.run(case, session)
        pages = report.get("pages") or []
        ok = bool(report.get("pass"))
        summary = {
            "planner": report.get("planner"),
            "pages": len(pages),
            "pageFail": [str(p.get("page")) for p in pages if not p.get("pass")],
            "autoPagination": bool((report.get("autoPagination") or {}).get("triggered")),
            "titleBlockOk": bool((report.get("titleBlock") or {}).get("ok")),
        }
        error = "" if ok else f"排版未通过：失败页 {summary['pageFail'] or '规则检查'}"
        return ok, summary, error, [] if ok else list(STAGE_ACTIONS["layout"])

    if name == "schematic":
        session = _ensure_session(case, session)
        state["session"] = session
        project_dir = _declared_project(case)
        if project_dir is None:
            return False, {}, "案例缺少 eda.json/eprj3 工程声明", list(STAGE_ACTIONS["schematic"])
        report = run_schematic(case, session, project_dir=project_dir)
        ok = bool(report.get("pass"))
        summary = {
            "total": report.get("total"),
            "matched": report.get("matched"),
            "placed": report.get("placed"),
            "noConnect": report.get("noConnect"),
            "missing": len(report.get("missing") or []),
            "wrong": len(report.get("wrong") or []),
            "badNoConnect": len(report.get("badNoConnect") or []),
            "extra": len(report.get("extra") or []),
        }
        error = "" if ok else f"原理图一致 {summary['matched']}/{summary['total']}"
        return ok, summary, error, [] if ok else list(STAGE_ACTIONS["schematic"])

    if name == "pcb":
        session = _ensure_session(case, session)
        state["session"] = session
        pcb_kwargs: dict[str, Any] = {"board_mm": state.get("board_mm")}
        if state.get("pcb_layout_rules") is not None:
            pcb_kwargs["layout_rules"] = state.get("pcb_layout_rules")
        if state.get("pcb_slot_fix"):
            pcb_kwargs["slot_fix"] = True
        report = run_pcb(case, session, **pcb_kwargs)
        files = report.get("files") or {}
        files_ok = bool(files) and all(isinstance(info, dict) and info.get("saved") for info in files.values())
        ok = bool(report.get("pass"))
        layout_info = report.get("layoutRules") if isinstance(report.get("layoutRules"), dict) else {}
        near_info = layout_info.get("near") if isinstance(layout_info.get("near"), dict) else {}
        drc_by_type = report.get("drcByType") if isinstance(report.get("drcByType"), dict) else {}
        slot_violations = report.get("slotViolations") if isinstance(report.get("slotViolations"), list) else []
        slot_drc = sum(int(v or 0) for k, v in drc_by_type.items() if "slot" in str(k).lower())
        if not slot_drc:
            slot_drc = len(slot_violations)
        summary = {
            "projectName": report.get("projectName"),
            "boardMm": report.get("boardMm"),
            "components": report.get("components"),
            "tracks": report.get("tracks"),
            "vias": report.get("vias"),
            "ratlines": report.get("ratlines"),
            "drc": report.get("drc"),
            "drcByType": report.get("drcByType"),
            "routeState": report.get("routeState"),
            "filesOk": files_ok,
            "layoutRulesEnabled": bool(layout_info.get("enabled")),
            "nearPlaced": near_info.get("placed"),
            "nearFallback": near_info.get("fallback"),
            "slotDrc": slot_drc,
            "slotViolations": len(slot_violations),
            "slotFixApplied": bool(state.get("pcb_slot_fix")),
        }
        error = "" if ok else f"飞线 {summary['ratlines']}、DRC {summary['drc']}"
        return ok, summary, error, [] if ok else list(STAGE_ACTIONS["pcb"])

    if name == "verify":
        report = verify_case(case)
        state["verifyReport"] = report
        ok = bool(report.get("pass"))
        summary = {
            "passed": report["summary"]["passed"],
            "total": report["summary"]["total"],
            "failed": list(report.get("failed") or []),
        }
        error = "" if ok else "verify 未通过：" + "、".join(report.get("failed") or [])
        actions = [] if ok else list(report.get("nextActions") or [])
        return ok, summary, error, actions

    raise ValueError(f"未知阶段 {name!r}")


def _choose_auto_fix(
    name: str,
    summary: dict,
    state: dict[str, Any],
    used: set[str],
) -> dict[str, Any] | None:
    """有界自动修复策略：只处理可确定性回退的场景，每个策略最多用一次。"""
    if name == "schematic" and "rerun-schematic" not in used:
        return {
            "kind": "rerun-schematic",
            "detail": "原理图逐引脚/排版补连后仍未通过，重跑一次 schematic（幂等补连）",
        }
    if name == "pcb" and "enable-slot-fix" not in used:
        slot_drc = summary.get("slotDrc")
        if not slot_drc:
            drc_by_type = summary.get("drcByType") if isinstance(summary.get("drcByType"), dict) else {}
            slot_drc = sum(int(v or 0) for k, v in drc_by_type.items() if "slot" in str(k).lower())
            slot_drc = slot_drc or int(summary.get("slotViolations") or 0)
        if slot_drc and not summary.get("slotFixApplied"):
            return {
                "kind": "enable-slot-fix",
                "detail": "PCB 存在槽区 DRC，启用槽区自动绕行（slot_fix=True，先备份工程目录）重试一次",
            }
    if name == "pcb" and summary.get("layoutRulesEnabled") and "disable-layout-rules" not in used:
        return {
            "kind": "disable-layout-rules",
            "detail": "PCB 在智能布局规则启用时未通过，回退传统布局（layout_rules=False）重试一次",
        }
    return None


def run_pipeline(
    case_dir: str | Path,
    *,
    wish: str | None = None,
    session: str | None = None,
    board_mm: tuple[float, float] | None = None,
    start: str | None = None,
    end: str = "verify",
    retries: int = 0,
    cols: int = 6,
    dry_run: bool = False,
    client: Any = None,
    auto_fix: bool = False,
) -> dict:
    """执行统一流水线并返回汇总；除 dry-run 外写 <case>/out/run-report.json。

    auto_fix=False（默认）时阶段失败即停；auto_fix=True 时启用有界修复：
    - schematic 失败后重跑一次（幂等补连）；
    - PCB 因槽区 DRC 失败时启用 slot_fix=True 重试一次（先备份工程目录）；
    - PCB 在智能布局规则启用时仍失败，回退 layout_rules=False 重试一次。
    每次修复写入 stages[*].autoFixes 与顶层 autoFix.applied。
    """
    case = Path(case_dir).resolve()
    if not case.exists() and not wish:
        raise FileNotFoundError(f"案例目录不存在：{case}（新案例请提供需求文本）")

    actual_start, stages = _planned_stages(case, wish, start, end)
    if dry_run:
        return {
            "case": case.name,
            "caseDir": str(case),
            "wish": wish or "",
            "dryRun": True,
            "start": actual_start,
            "end": end,
            "pass": True,
            "failedStage": None,
            "nextActions": [],
            "autoFix": {"enabled": bool(auto_fix), "applied": []},
            "stages": [{"name": name, "status": "planned"} for name in stages],
            "verify": None,
        }

    if wish:
        case.mkdir(parents=True, exist_ok=True)
    state: dict[str, Any] = {
        "session": session,
        "wish": wish,
        "board_mm": board_mm,
        "cols": cols,
        "client": client,
        "verifyReport": None,
        "pcb_layout_rules": None,
    }
    results: list[dict] = []
    failed_stage: str | None = None
    final_actions: list[str] = []
    all_fixes: list[dict] = []

    for name in stages:
        max_exception_attempts = 1 if name in ("plan", "place") else 1 + max(0, min(int(retries), 3))
        attempts = 0
        exception_failures = 0
        used_fixes: set[str] = set()
        stage_fixes: list[dict] = []
        outcome: dict | None = None
        while True:
            attempts += 1
            started = time.perf_counter()
            try:
                ok, summary, error, actions = _execute_stage(name, case, state)
            except Exception as exc:  # noqa: BLE001 - 阶段错误写进报告，不中断整份报告落盘
                duration = int((time.perf_counter() - started) * 1000)
                exception_failures += 1
                if exception_failures < max_exception_attempts:
                    continue
                exc_actions = list(STAGE_ACTIONS.get(name, []))
                if name in ("map", "place", "repair", "layout", "schematic", "pcb") and not state.get("session"):
                    exc_actions.append("确认嘉立创EDA专业版已打开工程，或传入 --session <id>")
                outcome = {"name": name, "status": "error", "attempts": attempts,
                           "durationMs": duration, "summary": {},
                           "error": f"{type(exc).__name__}: {exc}"[:800],
                           "nextActions": exc_actions, "autoFixes": stage_fixes}
                break
            duration = int((time.perf_counter() - started) * 1000)
            if ok:
                outcome = {"name": name, "status": "passed", "attempts": attempts,
                           "durationMs": duration, "summary": summary,
                           "autoFixes": stage_fixes}
                break
            fix = _choose_auto_fix(name, summary, state, used_fixes) if auto_fix else None
            if fix is not None:
                used_fixes.add(str(fix["kind"]))
                if fix["kind"] == "disable-layout-rules":
                    state["pcb_layout_rules"] = False
                elif fix["kind"] == "enable-slot-fix":
                    state["pcb_slot_fix"] = True
                applied = {**fix, "attempt": attempts}
                stage_fixes.append(applied)
                all_fixes.append({"stage": name, **applied})
                continue
            outcome = {"name": name, "status": "failed", "attempts": attempts,
                       "durationMs": duration, "summary": summary, "error": error,
                       "nextActions": actions or list(STAGE_ACTIONS.get(name, [])),
                       "autoFixes": stage_fixes}
            break
        results.append(outcome)  # type: ignore[arg-type]
        if outcome["status"] != "passed":
            failed_stage = name
            final_actions = list(outcome.get("nextActions") or [])
            break

    report = {
        "case": case.name,
        "caseDir": str(case),
        "wish": wish or "",
        "dryRun": False,
        "start": actual_start,
        "end": end,
        "session": state.get("session") or session or "",
        "pass": failed_stage is None and all(item["status"] == "passed" for item in results),
        "failedStage": failed_stage,
        "nextActions": final_actions,
        "autoFix": {"enabled": bool(auto_fix), "applied": all_fixes},
        "stages": results,
        "verify": state.get("verifyReport"),
    }
    out = case / "out"
    out.mkdir(parents=True, exist_ok=True)
    report_path = out / "run-report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    report["reportPath"] = str(report_path)
    return report
