"""MCP 服务端（stdio）：把 wishboard 的能力暴露成工具。

不引入第三方依赖，按 JSON-RPC 2.0 + MCP tools 子集实现：
initialize / tools/list / tools/call / ping。外部 Agent（Claude Code、Cursor、MCP 宿主）
配置 command = wishboard, args = ["mcp"] 即可调用。

返回约定：
- 每个工具结果都带 structuredContent（统一信封）：
  ok / tool / stage / failures / artifacts / nextActions / report；
- 原有四个工具（doctor/schematic/pcb/openapi）保留原 content 文本与 isError 语义，
  新增工具 content 文本为信封 JSON；
- 工具抛异常时 content 文本保留 "TypeError: ..." 形式，同时附带 error 信封。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Callable

from . import __version__

PROTOCOL_VERSION = "2024-11-05"


def _schema(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}


TOOLS: list[dict[str, Any]] = [
    {
        "name": "wishboard_doctor",
        "description": "探测运行环境：Python / git / 嘉立创EDA CLI / 开放平台密钥。缺什么直接说，不会自行安装。",
        "inputSchema": _schema({}, []),
    },
    {
        "name": "wishboard_schematic",
        "description": "原理图流水线：按案例 ir.json 补齐网络连接，再逐引脚回读比对。幂等，只补缺的引脚。",
        "inputSchema": _schema(
            {
                "case": {"type": "string", "description": "案例目录，例如 cases/practice-555"},
                "session": {"type": "string", "description": "EDA 会话 id；不填自动发现（优先用户窗口）"},
                "projectDir": {"type": "string", "description": ".eprj3 所在目录；缺省读 <案例>/eda.json"},
                "verifyOnly": {"type": "boolean", "description": "只回读比对，不补连"},
            },
            ["case"],
        ),
    },
    {
        "name": "wishboard_pcb",
        "description": "PCB 流水线：导入变更 → 按焊盘包围盒布局 → 自动布线 → DRC → 导出四份制造文件。",
        "inputSchema": _schema(
            {
                "case": {"type": "string", "description": "案例目录"},
                "session": {"type": "string", "description": "EDA 会话 id；不填自动发现"},
                "board": {"type": "string", "description": "板框 mm，例如 40x30；缺省取 ir.json"},
                "out": {"type": "string", "description": "制造文件导出目录；缺省 <案例>/out"},
                "layoutRules": {"type": "boolean", "description": "是否启用 PCB 智能布局规则；不填跟随 eda.json layoutRules.enabled"},
            },
            ["case"],
        ),
    },
    {
        "name": "wishboard_openapi",
        "description": "嘉立创开放平台透传：列出接口或直接调用某个接口，返回原始 JSON。",
        "inputSchema": _schema(
            {
                "path": {"type": "string", "description": "接口路径；留空表示列出全部接口"},
                "body": {"type": "object", "description": "请求体；列出接口时忽略"},
            },
            ["path"],
        ),
    },
    {
        "name": "wishboard_run",
        "description": "统一编排：自动/按阶段执行 plan→map→group→place→repair→layout→schematic→pcb→verify，失败即停并返回 nextActions。",
        "inputSchema": _schema(
            {
                "case": {"type": "string", "description": "案例目录，例如 cases/llm-555"},
                "wish": {"type": "string", "description": "一句话需求；新案例或需要重新 plan 时提供"},
                "session": {"type": "string", "description": "EDA 会话 id；不填按案例工程自动发现"},
                "board": {"type": "string", "description": "板框 mm，例如 40x30；缺省取 ir.json"},
                "from": {"type": "string", "description": "起始阶段：plan/map/group/place/repair/layout/schematic/pcb/verify"},
                "to": {"type": "string", "description": "结束阶段，默认 verify"},
                "retries": {"type": "integer", "description": "阶段异常时重试次数（0-3；plan/place 不重试）", "minimum": 0, "maximum": 3},
                "autoFix": {"type": "boolean", "description": "启用有界自动修复（默认 false）：原理图重跑一次、PCB 规则失败回退传统布局一次"},
                "cols": {"type": "integer", "description": "place 摆放列数", "minimum": 1},
                "dryRun": {"type": "boolean", "description": "只返回阶段计划，不调用模型/EDA"},
            },
            ["case"],
        ),
    },
    {
        "name": "wishboard_verify",
        "description": "统一验收：IR / 器件映射 / 电气预检（I2C 上拉、去耦覆盖、电源地命名）/ 设计工程 / 逐引脚网表 / 排版规则 / PCB DRC / 制造文件。",
        "inputSchema": _schema(
            {"case": {"type": "string", "description": "案例目录，例如 cases/env-monitor"}},
            ["case"],
        ),
    },
    {
        "name": "wishboard_plan",
        "description": "愿望 → 规格 spec.json + IR ir.json（模型只产出 JSON，确定性代码校验并回喂重试）。",
        "inputSchema": _schema(
            {
                "wish": {"type": "string", "description": "一句话需求"},
                "out": {"type": "string", "description": "输出案例目录；建议提供以便后续阶段使用"},
                "model": {"type": "string", "description": "覆盖模型名"},
            },
            ["wish"],
        ),
    },
    {
        "name": "wishboard_map",
        "description": "IR 器件 → 立创系统库真实器件，写 devices.json。未匹配不静默跳过。",
        "inputSchema": _schema(
            {
                "case": {"type": "string", "description": "案例目录"},
                "session": {"type": "string", "description": "EDA 会话 id；不填自动发现"},
                "limit": {"type": "integer", "description": "每个器件候选数", "minimum": 1},
            },
            ["case"],
        ),
    },
    {
        "name": "wishboard_group",
        "description": "按网表把器件聚成功能块，写 modules.json。",
        "inputSchema": _schema(
            {"case": {"type": "string", "description": "案例目录"}},
            ["case"],
        ),
    },
    {
        "name": "wishboard_place",
        "description": "在 EDA 里新建工程并按 devices.json 摆放器件（注意：会新建工程）。",
        "inputSchema": _schema(
            {
                "case": {"type": "string", "description": "案例目录"},
                "session": {"type": "string", "description": "EDA 会话 id"},
                "cols": {"type": "integer", "description": "摆放列数", "minimum": 1},
            },
            ["case", "session"],
        ),
    },
    {
        "name": "wishboard_repair",
        "description": "按引脚名修正 IR 中不存在的引脚号（确定性规则，不猜）。",
        "inputSchema": _schema(
            {
                "case": {"type": "string", "description": "案例目录"},
                "session": {"type": "string", "description": "EDA 会话 id"},
            },
            ["case", "session"],
        ),
    },
    {
        "name": "wishboard_layout",
        "description": "原理图排版：模块框/中文说明/直连导线/重叠与标题栏规则检查，写 schlayout-report.json。",
        "inputSchema": _schema(
            {
                "case": {"type": "string", "description": "案例目录"},
                "session": {"type": "string", "description": "EDA 会话 id"},
            },
            ["case", "session"],
        ),
    },
    {
        "name": "wishboard_revise",
        "description": "增量改版 v2：应用修订文件并继承修订链锁（含引脚级锁定），检查约束、计算影响、可选写回 IR/EDA；支持 history 查看修订链、restore 恢复版本。",
        "inputSchema": _schema(
            {
                "case": {"type": "string", "description": "案例目录"},
                "revision": {"type": "string", "description": "修订文件，相对案例目录，例如 revisions/REV-01.json；history/restore 时可省略"},
                "write": {"type": "boolean", "description": "写回 ir.json（备份并记录修订链 / restore 时写回）"},
                "sync": {"type": "boolean", "description": "把改参数/换料号写回已打开的 EDA 工程"},
                "session": {"type": "string", "description": "EDA 会话 id；sync 时必需"},
                "history": {"type": "boolean", "description": "只读列出修订链历史"},
                "restore": {"type": "string", "description": "恢复到修订链版本：REV-id 或 base（加 write 才写回 ir.json）"},
            },
            ["case"],
        ),
    },
    {
        "name": "wishboard_experience",
        "description": "检索经验记忆：layout（原理图排版，experience/layout.json）或 pcb（PCB 布局，experience/pcb.json）。",
        "inputSchema": _schema(
            {
                "search": {"type": "string", "description": "逗号分隔位号，按相似度检索"},
                "limit": {"type": "integer", "description": "返回记录条数", "minimum": 1},
                "kind": {"type": "string", "enum": ["layout", "pcb"], "description": "经验类型，缺省 layout"},
            },
            [],
        ),
    },
]

_TOOL_STAGE = {
    "wishboard_doctor": "doctor",
    "wishboard_schematic": "schematic",
    "wishboard_pcb": "pcb",
    "wishboard_openapi": "openapi",
    "wishboard_run": "run",
    "wishboard_verify": "verify",
    "wishboard_plan": "plan",
    "wishboard_map": "map",
    "wishboard_group": "group",
    "wishboard_place": "place",
    "wishboard_repair": "repair",
    "wishboard_layout": "layout",
    "wishboard_revise": "revise",
    "wishboard_experience": "experience",
}

_TOOL_ACTIONS = {
    "wishboard_run": ["查看 run-report.json 的 failedStage/nextActions，修正后重试 wishboard_run"],
    "wishboard_verify": ["按 verify-report.json 的 nextActions 补齐缺失阶段或修复失败项"],
    "wishboard_plan": ["检查 .env 模型配置与网络后重试 wishboard_plan"],
    "wishboard_map": ["查看 unmatched 候选，调整 IR 器件名/封装后重试 wishboard_map"],
    "wishboard_place": ["确认 EDA 会话可编辑并检查 place-report.json 的 failed"],
    "wishboard_repair": ["查看 repair-report.json 的 unresolved 并修正 IR 或器件引脚"],
    "wishboard_layout": ["查看 schlayout-report.json 的失败页与规则"],
    "wishboard_schematic": ["查看 schematic-report.json 的 missing/wrong/badNoConnect"],
    "wishboard_pcb": ["查看 pcb-report.json 的 drcByType/ratlines，必要时调整板框或间距"],
    "wishboard_revise": ["检查修订文件与 lockedViolations 后重试"],
}


def _envelope(
    tool: str,
    stage: str,
    ok: bool,
    *,
    report: Any = None,
    failures: list[Any] | None = None,
    artifacts: list[Any] | None = None,
    next_actions: list[Any] | None = None,
) -> dict[str, Any]:
    return {
        "ok": bool(ok),
        "tool": tool,
        "stage": stage,
        "failures": [str(item) for item in (failures or [])],
        "artifacts": [str(item) for item in (artifacts or [])],
        "nextActions": [str(item) for item in (next_actions or [])],
        "report": report,
    }


def _tool_result(envelope: dict[str, Any], *, text: str | None = None, is_error: bool | None = None) -> dict[str, Any]:
    if text is None:
        text = json.dumps(envelope, ensure_ascii=False, indent=2)
    if is_error is None:
        is_error = not envelope["ok"]
    return {"envelope": envelope, "text": text, "isError": bool(is_error)}


def _parse_board(raw: Any) -> tuple[float, float] | None:
    text = str(raw or "").strip()
    if not text:
        return None
    width, height = text.lower().replace("*", "x").split("x")
    return (float(width), float(height))


def _case_str(args: dict[str, Any]) -> str:
    return str(args.get("case") or "").strip()


def _schematic_failures(report: dict[str, Any]) -> list[str]:
    failures: list[str] = []
    for item in report.get("missing") or []:
        failures.append(f"未连 {item.get('ref')}.{item.get('pin')} 期望 {item.get('want')}")
    for item in report.get("wrong") or []:
        failures.append(f"名字不符 {item.get('ref')}.{item.get('pin')} 期望 {item.get('want')} 实际 {item.get('got')}")
    for item in report.get("badNoConnect") or []:
        failures.append(f"悬空脚被误连 {item.get('ref')}.{item.get('pin')} -> {item.get('got')}")
    if not failures and not report.get("pass"):
        failures.append(f"逐引脚比对未通过 {report.get('matched')}/{report.get('total')}")
    return failures[:30]


def _pcb_failures(report: dict[str, Any]) -> list[str]:
    failures: list[str] = []
    if report.get("ratlines"):
        failures.append(f"飞线 {report.get('ratlines')}")
    if report.get("drc"):
        failures.append(f"DRC {report.get('drc')}: {json.dumps(report.get('drcByType') or {}, ensure_ascii=False)}")
    if not failures and not report.get("pass"):
        failures.append("PCB 流水线未通过")
    return failures


def _run_doctor(_args: dict[str, Any]) -> dict[str, Any]:
    from .env import detect

    report = detect()
    rows = [f"{p.name}: {'OK' if p.ok else ('可选' if p.name in report.OPTIONAL else 'FAIL')} - {p.detail}" for p in report.probes]
    hints = [f"{p.name}: {p.hint}" for p in report.probes if not p.ok and p.hint]
    text = "\n".join(rows + (["", "待补齐："] + hints if hints else []))
    payload = {"probes": [{"name": p.name, "ok": p.ok, "detail": p.detail, "hint": p.hint} for p in report.probes]}
    failures = [f"{p.name}: {p.detail}" for p in report.probes if not p.ok and p.name not in report.OPTIONAL]
    env = _envelope("wishboard_doctor", "doctor", report.ok, report=payload,
                    failures=failures, next_actions=hints)
    return _tool_result(env, text=text, is_error=False)


def _run_schematic(args: dict[str, Any]) -> dict[str, Any]:
    from .schematic import run

    case = _case_str(args)
    report = run(
        case,
        args.get("session"),
        project_dir=args.get("projectDir") or None,
        verify_only=bool(args.get("verifyOnly", False)),
    )
    ok = bool(report.get("pass"))
    env = _envelope(
        "wishboard_schematic", "schematic", ok, report=report,
        failures=_schematic_failures(report),
        artifacts=[str(Path(case) / "out" / "schematic-report.json")],
        next_actions=[] if ok else _TOOL_ACTIONS["wishboard_schematic"],
    )
    return _tool_result(env, text=json.dumps(report, ensure_ascii=False, indent=2), is_error=False)


def _run_pcb(args: dict[str, Any]) -> dict[str, Any]:
    from .pcb import run

    case = _case_str(args)
    size = _parse_board(args.get("board"))
    out = args.get("out") or str(Path(case) / "out")
    report = run(
        case, args.get("session"), board_mm=size, out_dir=args.get("out") or None,
        layout_rules=args.get("layoutRules"),
    )
    ok = bool(report.get("pass"))
    files = report.get("files") or {}
    env = _envelope(
        "wishboard_pcb", "pcb", ok, report=report,
        failures=_pcb_failures(report),
        artifacts=[str(Path(out) / name) for name in files],
        next_actions=[] if ok else _TOOL_ACTIONS["wishboard_pcb"],
    )
    return _tool_result(env, text=json.dumps(report, ensure_ascii=False, indent=2), is_error=False)


def _run_openapi(args: dict[str, Any]) -> dict[str, Any]:
    from . import openapi

    path = (args.get("path") or "").strip()
    if not path:
        endpoints = openapi.list_endpoints()
        text = "\n".join(f"{e.get('path')}  {e.get('title')}" for e in endpoints)
        env = _envelope("wishboard_openapi", "openapi", True, report={"endpoints": endpoints})
        return _tool_result(env, text=text, is_error=False)
    result = openapi.call(path, args.get("body") or {})
    env = _envelope("wishboard_openapi", "openapi", True, report=result)
    return _tool_result(env, text=json.dumps(result, ensure_ascii=False, indent=2), is_error=False)


def _run_run(args: dict[str, Any]) -> dict[str, Any]:
    from . import orchestrator

    report = orchestrator.run_pipeline(
        _case_str(args),
        wish=args.get("wish") or None,
        session=args.get("session") or None,
        board_mm=_parse_board(args.get("board")),
        start=args.get("from") or None,
        end=args.get("to") or "verify",
        retries=int(args.get("retries") or 0),
        cols=int(args.get("cols") or 6),
        dry_run=bool(args.get("dryRun", False)),
        auto_fix=bool(args.get("autoFix", False)),
    )
    ok = bool(report.get("pass"))
    failures: list[str] = []
    failed = report.get("failedStage")
    if failed:
        info = next((item for item in report.get("stages") or [] if item.get("name") == failed), {})
        failures.append(f"{failed}: {info.get('error') or '未通过'}")
    artifacts = [report["reportPath"]] if report.get("reportPath") else []
    env = _envelope("wishboard_run", "run", ok, report=report, failures=failures,
                    artifacts=artifacts, next_actions=report.get("nextActions"))
    return _tool_result(env)


def _run_verify(args: dict[str, Any]) -> dict[str, Any]:
    from .verify import verify_case

    report = verify_case(_case_str(args))
    ok = bool(report.get("pass"))
    failures = [
        f"{item.get('id')}: {item.get('detail')}"
        for item in (report.get("checks") or []) if not item.get("ok")
    ] or list(report.get("failed") or [])
    artifacts = [report["reportPath"]] if report.get("reportPath") else []
    env = _envelope("wishboard_verify", "verify", ok, report=report, failures=failures,
                    artifacts=artifacts, next_actions=report.get("nextActions"))
    return _tool_result(env)


def _run_plan(args: dict[str, Any]) -> dict[str, Any]:
    from . import spec_agent
    from .llm import Client

    out = args.get("out") or None
    client = Client(model=args.get("model") or None)
    report = spec_agent.plan(args["wish"], client=client, out_dir=out)
    artifacts = []
    if out:
        artifacts = [str(Path(out) / "spec.json"), str(Path(out) / "ir.json")]
    env = _envelope(
        "wishboard_plan", "plan", True, report=report, artifacts=artifacts,
        next_actions=[] if out else ["提供 out 目录以便后续 map/verify 使用这些文件"],
    )
    return _tool_result(env)


def _run_map(args: dict[str, Any]) -> dict[str, Any]:
    from . import mapping as mapping_mod
    from .ir import IR

    case = Path(_case_str(args))
    ir = IR.load(case / "ir.json")
    results, summary = mapping_mod.resolve(
        ir, session=args.get("session") or None, limit=int(args.get("limit") or 5)
    )
    target = mapping_mod.save(results, summary, case / "devices.json")
    ok = bool(summary.get("pass"))
    failures = [
        f"{item.get('ref')} {item.get('part')} 候选：{'、'.join(item.get('candidates') or []) or '无'}"
        for item in (summary.get("unmatched") or [])
    ]
    report = {"summary": summary, "devices": [res.as_dict() for res in results]}
    env = _envelope("wishboard_map", "map", ok, report=report, failures=failures,
                    artifacts=[str(target)],
                    next_actions=[] if ok else _TOOL_ACTIONS["wishboard_map"])
    return _tool_result(env)


def _run_group(args: dict[str, Any]) -> dict[str, Any]:
    from . import grouping as grouping_mod
    from .ir import IR

    case = Path(_case_str(args))
    ir = IR.load(case / "ir.json")
    modules = grouping_mod.build(ir)
    payload = {
        "case": case.name,
        "modules": [m.as_dict() for m in modules],
        "order": grouping_mod.order_refs(modules),
    }
    target = case / "modules.json"
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    env = _envelope("wishboard_group", "group", True, report=payload, artifacts=[str(target)])
    return _tool_result(env)


def _run_place(args: dict[str, Any]) -> dict[str, Any]:
    from . import place as place_mod

    case = _case_str(args)
    report = place_mod.place(case, args["session"], cols=int(args.get("cols") or 6))
    ok = bool(report.get("pass"))
    failures = [
        f"{item.get('ref')} {item.get('device')} {item.get('err')}"
        for item in (report.get("failed") or [])
    ]
    env = _envelope(
        "wishboard_place", "place", ok, report=report, failures=failures,
        artifacts=[str(Path(case) / "out" / "place-report.json")],
        next_actions=[] if ok else _TOOL_ACTIONS["wishboard_place"],
    )
    return _tool_result(env)


def _run_repair(args: dict[str, Any]) -> dict[str, Any]:
    from . import repair as repair_mod

    case = _case_str(args)
    report = repair_mod.run(case, args["session"])
    ok = bool(report.get("pass"))
    failures = [
        f"{item.get('ref')}.{item.get('pin')} {item.get('reason')}"
        for item in (report.get("unresolved") or [])
    ]
    env = _envelope(
        "wishboard_repair", "repair", ok, report=report, failures=failures,
        artifacts=[str(Path(case) / "out" / "repair-report.json")],
        next_actions=[] if ok else _TOOL_ACTIONS["wishboard_repair"],
    )
    return _tool_result(env)


def _run_layout(args: dict[str, Any]) -> dict[str, Any]:
    from . import schlayout as schlayout_mod

    case = _case_str(args)
    report = schlayout_mod.run(case, args["session"])
    ok = bool(report.get("pass"))
    failures = [f"页 {p.get('page')} 未通过" for p in (report.get("pages") or []) if not p.get("pass")]
    if not failures and not ok:
        failures.append("原理图排版规则未通过")
    env = _envelope(
        "wishboard_layout", "layout", ok, report=report, failures=failures,
        artifacts=[str(Path(case) / "out" / "schlayout-report.json")],
        next_actions=[] if ok else _TOOL_ACTIONS["wishboard_layout"],
    )
    return _tool_result(env)


def _run_revise(args: dict[str, Any]) -> dict[str, Any]:
    from . import revise as revise_mod

    case = Path(_case_str(args))
    write = bool(args.get("write", False))
    if args.get("history"):
        if args.get("restore"):
            raise ValueError("history 与 restore 不能同时使用")
        report = revise_mod.chain_history(case)
        artifacts = [report["chainFile"]] if report.get("exists") and report.get("chainFile") else []
        env = _envelope("wishboard_revise", "revise", bool(report.get("pass", True)),
                        report=report, artifacts=artifacts)
        return _tool_result(env)
    if args.get("restore"):
        if args.get("sync"):
            raise ValueError("restore 不支持 sync")
        report = revise_mod.restore_revision(case, str(args["restore"]), write=write)
        next_actions = [] if report.get("written") else ["当前为恢复预览；确认后加 write=true 写回 ir.json"]
        artifacts = [report["chainFile"]] if report.get("chainFile") else []
        env = _envelope("wishboard_revise", "revise", bool(report.get("pass", True)),
                        report=report, artifacts=artifacts, next_actions=next_actions)
        return _tool_result(env)
    if not args.get("revision"):
        raise ValueError("需要 revision，或使用 history 查看修订链 / restore 恢复版本")
    revision = Path(str(args["revision"]))
    if not revision.is_absolute():
        revision = case / revision
    sync = bool(args.get("sync", False))
    session = args.get("session") or None
    if sync and not session:
        raise ValueError("sync 需要 session：要写回哪个已打开的工程必须说清楚")
    report = revise_mod.run(case, revision, write=write, session=session if sync else None)
    ok = bool(report.get("pass"))
    failures = list(report.get("lockedViolations") or [])
    if not ok and not failures:
        failures.append("改版未通过")
    next_actions: list[str] = [] if ok else list(_TOOL_ACTIONS["wishboard_revise"])
    if report.get("needsReverify"):
        next_actions.append("重新运行受影响阶段复验：" + "；".join(str(x) for x in report["needsReverify"]))
    env = _envelope("wishboard_revise", "revise", ok, report=report, failures=failures,
                    next_actions=next_actions)
    return _tool_result(env)


def _run_experience(args: dict[str, Any]) -> dict[str, Any]:
    from . import experience as exp_mod

    kind = str(args.get("kind") or "layout").strip().lower()
    if kind not in ("layout", "pcb"):
        raise ValueError("kind 只能是 layout 或 pcb")
    store = exp_mod.default_pcb_path() if kind == "pcb" else None
    search = str(args.get("search") or "").strip()
    limit = int(args.get("limit") or 10)
    if search:
        refs = [s.strip() for s in search.replace("，", ",").split(",") if s.strip()]
        records = exp_mod.find_similar(refs, top=limit, path=store)
    else:
        records = exp_mod.list_records(limit=limit, path=store)
    env = _envelope(
        "wishboard_experience", "experience", True,
        report={"kind": kind, "search": search, "records": records},
        artifacts=[str(store or exp_mod.default_path())],
    )
    return _tool_result(env)


HANDLERS: dict[str, Callable[[dict[str, Any]], Any]] = {
    "wishboard_doctor": _run_doctor,
    "wishboard_schematic": _run_schematic,
    "wishboard_pcb": _run_pcb,
    "wishboard_openapi": _run_openapi,
    "wishboard_run": _run_run,
    "wishboard_verify": _run_verify,
    "wishboard_plan": _run_plan,
    "wishboard_map": _run_map,
    "wishboard_group": _run_group,
    "wishboard_place": _run_place,
    "wishboard_repair": _run_repair,
    "wishboard_layout": _run_layout,
    "wishboard_revise": _run_revise,
    "wishboard_experience": _run_experience,
}


def handle(request: dict[str, Any]) -> dict[str, Any] | None:
    """处理一条 JSON-RPC 请求；通知类消息返回 None。"""
    method = request.get("method")
    req_id = request.get("id")

    if method == "initialize":
        return {
            "jsonrpc": "2.0", "id": req_id,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "wishboard", "version": __version__},
            },
        }
    if method in ("notifications/initialized", "initialized"):
        return None
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        params = request.get("params") or {}
        name = params.get("name")
        arguments = params.get("arguments") or {}
        handler = HANDLERS.get(name)
        if handler is None:
            return {
                "jsonrpc": "2.0", "id": req_id,
                "result": {"content": [{"type": "text", "text": f"未知工具：{name}"}], "isError": True},
            }
        try:
            res = handler(arguments)
        except Exception as exc:  # noqa: BLE001 - 工具失败要让调用方看见原因
            text = f"{type(exc).__name__}: {exc}"
            env = _envelope(
                str(name), _TOOL_STAGE.get(str(name), ""), False, failures=[text],
                next_actions=_TOOL_ACTIONS.get(str(name), []),
            )
            return {
                "jsonrpc": "2.0", "id": req_id,
                "result": {"content": [{"type": "text", "text": text}], "isError": True,
                           "structuredContent": env},
            }
        if isinstance(res, dict) and "envelope" in res:
            env = res["envelope"]
            text = res.get("text")
            if text is None:
                text = json.dumps(env, ensure_ascii=False, indent=2)
            is_error = res.get("isError")
            if is_error is None:
                is_error = not env.get("ok")
            return {
                "jsonrpc": "2.0", "id": req_id,
                "result": {"content": [{"type": "text", "text": text}],
                           "isError": bool(is_error), "structuredContent": env},
            }
        # 保持对返回纯字符串的自定义 handler 兼容。
        text = res if isinstance(res, str) else json.dumps(res, ensure_ascii=False, indent=2)
        return {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": text}], "isError": False}}

    return {
        "jsonrpc": "2.0", "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def serve(stdin=None, stdout=None) -> int:
    """逐行读 JSON-RPC，逐行写响应。空行忽略，坏 JSON 回一个解析错误。"""
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError as exc:
            stdout.write(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}}) + "\n")
            stdout.flush()
            continue
        response = handle(request)
        if response is not None:
            stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            stdout.flush()
    return 0
