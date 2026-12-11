"""最小 MCP 服务端（stdio）：把 wishboard 的能力暴露成工具。

不引入第三方依赖，按 JSON-RPC 2.0 + MCP tools 子集实现：
initialize / tools/list / tools/call / ping。外部 Agent（Claude Code、Cursor、MCP 宿主）
配置 command = wishboard, args = ["mcp"] 即可调用。
"""

from __future__ import annotations

import json
import sys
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
                "session": {"type": "string", "description": "EDA 会话 id（lceda-pro session list）"},
                "projectDir": {"type": "string", "description": ".eprj3 所在目录；缺省读 <案例>/eda.json"},
                "verifyOnly": {"type": "boolean", "description": "只回读比对，不补连"},
            },
            ["case", "session"],
        ),
    },
    {
        "name": "wishboard_pcb",
        "description": "PCB 流水线：导入变更 → 按焊盘包围盒布局 → 自动布线 → DRC → 导出四份制造文件。",
        "inputSchema": _schema(
            {
                "case": {"type": "string", "description": "案例目录"},
                "session": {"type": "string", "description": "EDA 会话 id"},
                "board": {"type": "string", "description": "板框 mm，例如 40x30；缺省取 ir.json"},
                "out": {"type": "string", "description": "制造文件导出目录；缺省 <案例>/out"},
            },
            ["case", "session"],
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
]


def _run_doctor(_args: dict[str, Any]) -> str:
    from .env import detect

    report = detect()
    rows = [f"{p.name}: {'OK' if p.ok else ('可选' if p.name in report.OPTIONAL else 'FAIL')} - {p.detail}" for p in report.probes]
    hints = [f"{p.name}: {p.hint}" for p in report.probes if not p.ok and p.hint]
    return "\n".join(rows + (["", "待补齐："] + hints if hints else []))


def _run_schematic(args: dict[str, Any]) -> str:
    from .schematic import run

    report = run(
        args["case"],
        args["session"],
        project_dir=args.get("projectDir") or None,
        verify_only=bool(args.get("verifyOnly", False)),
    )
    return json.dumps(report, ensure_ascii=False, indent=2)


def _run_pcb(args: dict[str, Any]) -> str:
    from .pcb import run

    size = None
    raw = (args.get("board") or "").strip()
    if raw:
        width, height = raw.lower().replace("*", "x").split("x")
        size = (float(width), float(height))
    report = run(args["case"], args["session"], board_mm=size, out_dir=args.get("out") or None)
    return json.dumps(report, ensure_ascii=False, indent=2)


def _run_openapi(args: dict[str, Any]) -> str:
    from . import openapi

    path = (args.get("path") or "").strip()
    if not path:
        endpoints = openapi.list_endpoints()
        return "\n".join(f"{e.get('path')}  {e.get('title')}" for e in endpoints)
    return json.dumps(openapi.call(path, args.get("body") or {}), ensure_ascii=False, indent=2)


HANDLERS: dict[str, Callable[[dict[str, Any]], str]] = {
    "wishboard_doctor": _run_doctor,
    "wishboard_schematic": _run_schematic,
    "wishboard_pcb": _run_pcb,
    "wishboard_openapi": _run_openapi,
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
            text = handler(arguments)
        except Exception as exc:  # noqa: BLE001 - 工具失败要让调用方看见原因
            return {
                "jsonrpc": "2.0", "id": req_id,
                "result": {"content": [{"type": "text", "text": f"{type(exc).__name__}: {exc}"}], "isError": True},
            }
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
