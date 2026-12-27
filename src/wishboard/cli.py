"""命令行入口。"""

from __future__ import annotations

import json
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from . import __version__
from .env import detect
from .pcb import run as run_pcb
from . import grouping as grouping_mod
from . import mapping as mapping_mod
from . import place as place_mod
from . import repair as repair_mod
from . import revise as revise_mod
from . import schlayout as schlayout_mod
from . import spec_agent
from . import openapi as jlc
from . import experience as exp_mod
from . import session as session_mod
from .schematic import run as run_schematic
from . import orchestrator as orchestrator_mod
from . import verify as verify_mod
from . import review as review_mod

app = typer.Typer(add_completion=False, help="WishBoard：一句话到一块能下厂的板")
console = Console()


@app.command()
def version() -> None:
    """打印版本号。"""
    console.print(f"wishboard {__version__}")


@app.command()
def doctor() -> None:
    """探测 Python / git / 嘉立创EDA 专业版 CLI，缺什么直接说。"""
    report = detect()
    table = Table(title="环境自检", show_lines=False)
    table.add_column("项目")
    table.add_column("状态")
    table.add_column("详情")
    for probe in report.probes:
        if probe.ok:
            state = "[green]OK[/green]"
        elif probe.name in report.OPTIONAL:
            state = "[yellow]可选[/yellow]"
        else:
            state = "[red]FAIL[/red]"
        table.add_row(probe.name, state, probe.detail)
    console.print(table)
    for probe in report.probes:
        if not probe.ok and probe.hint:
            console.print(f"[yellow]· {probe.name}：{probe.hint}[/yellow]")
    if not report.ok:
        raise typer.Exit(code=1)


@app.command()
def pcb(
    case: str = typer.Argument(..., help="案例目录，例如 cases/practice-555"),
    session: str = typer.Option("", "--session", "-s", help="EDA 会话 id；不填则自动发现（优先用户窗口、其次 CLI 窗口）"),
    board: str = typer.Option("", "--board", help="板框尺寸 mm，例如 40x30；不填则取 ir.json 的 board_mm"),
    out: str = typer.Option("", "--out", help="制造文件导出目录；缺省为 <案例>/out"),
    slot_fix: bool = typer.Option(False, "--slot-fix", help="实验：布线后尝试绕开槽区（会改写走线，默认关闭）"),
    no_layout_rules: bool = typer.Option(False, "--no-layout-rules", help="本次禁用 PCB 智能布局规则（用于开关对照实验）"),
    as_json: bool = typer.Option(False, "--json", help="只打印 JSON，便于脚本调用"),
) -> None:
    """PCB 流水线：导入变更 → 布局 → 布线 → DRC → 导出四份制造文件。"""
    size = None
    if board:
        try:
            width_text, height_text = board.lower().replace("*", "x").split("x")
            size = (float(width_text), float(height_text))
        except ValueError:
            console.print(f"[red]--board 格式应为 40x30，收到 {board!r}[/red]")
            raise typer.Exit(code=2)

    try:
        report = run_pcb(
            case, session or None, board_mm=size, out_dir=out or None, slot_fix=slot_fix,
            layout_rules=False if no_layout_rules else None,
        )
    except Exception as exc:  # noqa: BLE001 - 直接把 CLI 的错误原样给人看
        console.print(f"[red]失败：{exc}[/red]")
        raise typer.Exit(code=1)

    if as_json:
        console.print_json(json.dumps(report, ensure_ascii=False))
    else:
        table = Table(title=f"PCB 流水线 · {report['case']}")
        table.add_column("项")
        table.add_column("值")
        table.add_row("板框", " x ".join(str(v) for v in report["boardMm"]) + " mm")
        table.add_row("器件", str(report["components"]))
        table.add_row("走线 / 过孔", f"{report['tracks']} / {report['vias']}")
        table.add_row("飞线", str(report["ratlines"]))
        table.add_row("DRC", str(report["drc"]))
        table.add_row("布线作业", str(report["routeState"]))
        for name, info in (report.get("files") or {}).items():
            state = "OK" if isinstance(info, dict) and info.get("saved") else "FAIL"
            table.add_row(f"  {name}", state)
        console.print(table)
        verdict = "[green]通过（0 飞线、0 DRC）[/green]" if report["pass"] else "[yellow]未通过：见上表[/yellow]"
        console.print(verdict)

    if not report["pass"]:
        raise typer.Exit(code=1)


@app.command()
def schematic(
    case: str = typer.Argument(..., help="案例目录，例如 cases/practice-555"),
    session: str = typer.Option("", "--session", "-s", help="EDA 会话 id；不填则自动发现"),
    project_dir: str = typer.Option("", "--project-dir", help=".eprj3 所在目录；不填则读 <案例>/eda.json"),
    verify_only: bool = typer.Option(False, "--verify-only", help="只回读比对，不补连"),
    as_json: bool = typer.Option(False, "--json", help="只打印 JSON"),
) -> None:
    """原理图流水线：按 ir.json 补落网络标签，再逐引脚回读比对。"""
    target = Path(project_dir) if project_dir else _project_dir_from_case(Path(case))
    if target is None:
        console.print("[red]找不到工程目录：给 --project-dir，或在案例目录放 eda.json[/red]")
        raise typer.Exit(code=2)
    try:
        report = run_schematic(case, session or None, project_dir=target, verify_only=verify_only)
    except Exception as exc:  # noqa: BLE001
        console.print(f"[red]失败：{exc}[/red]")
        raise typer.Exit(code=1)

    if as_json:
        console.print_json(json.dumps(report, ensure_ascii=False))
    else:
        table = Table(title=f"原理图流水线 · {report['case']}")
        table.add_column("项")
        table.add_column("值")
        table.add_row("IR 端点", str(report["total"]))
        table.add_row("网表一致", str(report["matched"]))
        table.add_row("本次补连", str(report["placed"]))
        table.add_row("未连", str(len(report["missing"])))
        table.add_row("名字不符", str(len(report["wrong"])))
        table.add_row("悬空脚被误连", str(len(report["badNoConnect"])))
        console.print(table)
        for item in report["missing"][:5]:
            console.print(f"[yellow]  未连 {item['ref']}.{item['pin']} 期望 {item['want']}[/yellow]")
        console.print("[green]通过（逐引脚一致）[/green]" if report["pass"] else "[red]未通过：见上表[/red]")

    if not report["pass"]:
        raise typer.Exit(code=1)


@app.command()
def openapi(
    path: str = typer.Argument("", help="接口路径，例如 /lcsc/openapi/bom/search"),
    list_only: bool = typer.Option(False, "--list", help="列出全部接口（不需要密钥）"),
    body: str = typer.Option("{}", "--body", help="请求体 JSON"),
) -> None:
    """开放平台透传：列接口、看字段、试调用。"""
    try:
        if list_only or not path:
            endpoints = jlc.list_endpoints()
            table = Table(title=f"开放平台接口 {len(endpoints)} 个")
            table.add_column("路径")
            table.add_column("名称")
            table.add_column("字段数", justify="right")
            for item in endpoints:
                table.add_row(item.get("path", ""), item.get("title", ""), str(item.get("fieldCount", "")))
            console.print(table)
            console.print("[dim]完整字段示例：wishboard openapi --list 之后用 -h 看单个接口[/dim]")
            return
        payload = json.loads(body)
        result = jlc.call(path, payload)
        console.print_json(json.dumps(result, ensure_ascii=False))
    except json.JSONDecodeError as exc:
        console.print(f"[red]--body 不是合法 JSON：{exc}[/red]")
        raise typer.Exit(code=2)
    except jlc.OpenApiError as exc:
        console.print(f"[red]{exc}[/red]")
        if exc.hint:
            console.print(f"[yellow]· {exc.hint}[/yellow]")
        raise typer.Exit(code=1)


@app.command()
def mcp() -> None:
    """以 stdio 方式启动 MCP 服务端（供外部 Agent 调用）。"""
    from .mcp_server import serve

    raise typer.Exit(code=serve())


@app.command()
def plan(
    wish: str = typer.Argument(..., help="一句话愿望，例如：锂电池供电的 555 呼吸灯，Type-C 充电"),
    out: str = typer.Option("", "--out", help="输出目录（写 spec.json / ir.json）"),
    model: str = typer.Option("", "--model", help="覆盖模型名（默认取 .env 的 DEEPSEEK_MODEL）"),
    as_json: bool = typer.Option(False, "--json", help="只打印 JSON"),
) -> None:
    """愿望 → 规格 → IR（模型产出 JSON，确定性代码校验）。"""
    from .llm import Client, LLMError

    client = Client(model=model or None)
    try:
        report = spec_agent.plan(wish, client=client, out_dir=out or None)
    except LLMError as exc:
        console.print(f"[red]模型调用失败：{exc}[/red]")
        raise typer.Exit(code=1)

    if as_json:
        console.print_json(json.dumps(report, ensure_ascii=False))
    else:
        table = Table(title="愿望 → IR")
        table.add_column("项")
        table.add_column("值")
        table.add_row("模型", str(report["model"]))
        table.add_row("产品名", str(report["title"]))
        table.add_row("验收项", str(report["acceptance"]))
        table.add_row("缺项", "、".join(report["missing"]) if report["missing"] else "无")
        table.add_row("规格重试 / IR 重试", f"{report['specRetries']} / {report['irRetries']}")
        table.add_row("IR 统计", json.dumps(report["stats"], ensure_ascii=False))
        console.print(table)
        if out:
            console.print(f"[dim]已写入 {out}/spec.json 与 {out}/ir.json[/dim]")


@app.command()
def repair(
    case: str = typer.Argument(..., help="案例目录，读 ir.json 并原地修正"),
    session: str = typer.Option(..., "--session", "-s", help="EDA 会话 id（需要工程里有已摆放的器件）"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """按引脚名修正 IR 里不存在的引脚号（确定性规则，不猜）。"""
    try:
        report = repair_mod.run(case, session)
    except Exception as exc:  # noqa: BLE001
        console.print(f"[red]修正失败：{exc}[/red]")
        raise typer.Exit(code=1)

    if as_json:
        console.print_json(json.dumps(report, ensure_ascii=False))
    else:
        table = Table(title=f"引脚重映射 · {report['case']}")
        table.add_column("项")
        table.add_column("值")
        table.add_row("改动", str(len(report["changes"])))
        table.add_row("未解析", str(len(report["unresolved"])))
        table.add_row("IR 统计", json.dumps(report["stats"], ensure_ascii=False))
        console.print(table)
        for item in report["changes"][:10]:
            console.print(f"  · {item['net']}.{item['ref']}.{item['from']} → {','.join(item['to'])}（{item['by']}）")
        for item in report["unresolved"][:6]:
            console.print(f"[yellow]  · 未解析 {item['net']}.{item['ref']}.{item['pin']} {item['reason']}[/yellow]")
    if not report["pass"]:
        raise typer.Exit(code=1)


@app.command()
def place(
    case: str = typer.Argument(..., help="案例目录，读 ir.json + devices.json"),
    session: str = typer.Option(..., "--session", "-s", help="EDA 会话 id（会用它在 EDA 里新建工程）"),
    cols: int = typer.Option(6, "--cols", help="摆放列数"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """在 EDA 里建工程并按 devices.json 摆放器件。"""
    try:
        report = place_mod.place(case, session, cols=cols)
    except Exception as exc:  # noqa: BLE001
        console.print(f"[red]摆放失败：{exc}[/red]")
        raise typer.Exit(code=1)

    if as_json:
        console.print_json(json.dumps(report, ensure_ascii=False))
    else:
        table = Table(title=f"摆放 · {report['case']}")
        table.add_column("项")
        table.add_column("值")
        table.add_row("工程", str(report["projectName"]))
        table.add_row("原理图 / 页", f"{report['schematic']} / {report['page']}")
        table.add_row("已放置", str(report["placed"]))
        table.add_row("失败", str(len(report["failed"] or [])))
        console.print(table)
        for item in (report["failed"] or [])[:6]:
            console.print(f"[yellow]  · {item['ref']} {item.get('device')} {item.get('err')}[/yellow]")
        console.print("[green]通过[/green]" if report["pass"] else "[red]未通过[/red]")
    if not report["pass"]:
        raise typer.Exit(code=1)


@app.command("map")
def map_devices(
    case: str = typer.Argument(..., help="案例目录，读其中的 ir.json"),
    session: str = typer.Option("", "--session", help="EDA 会话 id；不填自动发现（需要一个开着编辑器的会话）"),
    limit: int = typer.Option(5, "--limit", help="每个器件取几个候选"),
    as_json: bool = typer.Option(False, "--json", help="只打印 JSON"),
) -> None:
    """把 IR 里的器件名映射到立创系统库的真实器件，写 devices.json。"""
    from .ir import IR

    case_dir = Path(case)
    ir_path = case_dir / "ir.json"
    if not ir_path.exists():
        console.print(f"[red]找不到 {ir_path}[/red]")
        raise typer.Exit(code=2)
    ir = IR.load(ir_path)
    try:
        results, summary = mapping_mod.resolve(ir, session=session or None, limit=limit)
    except Exception as exc:  # noqa: BLE001
        console.print(f"[red]库检索失败：{exc}[/red]")
        raise typer.Exit(code=1)
    target = mapping_mod.save(results, summary, case_dir / "devices.json")

    if as_json:
        console.print_json(json.dumps({"summary": summary, "devices": [r.as_dict() for r in results]}, ensure_ascii=False))
    else:
        table = Table(title=f"器件映射 · {case_dir.name}")
        table.add_column("位号")
        table.add_column("IR 器件名")
        table.add_column("库器件")
        table.add_column("封装")
        table.add_column("置信度")
        for res in results:
            mark = "" if res.ok else "[red]✗[/red] "
            table.add_row(res.ref, res.part, mark + str(res.device or "—"),
                          str(res.footprint or "—"), f"{res.confidence:.2f}")
        console.print(table)
        if summary["unmatched"]:
            console.print(f"[yellow]未匹配 {len(summary['unmatched'])} 个：[/yellow]")
            for item in summary["unmatched"][:8]:
                console.print(f"  · {item['ref']} {item['part']}  候选：{'、'.join(item['candidates']) or '无'}")
        for item in summary.get("warnings") or []:
            console.print(f"[yellow]提示：{'、'.join(item['parts'])} 都匹配到同一个器件 {item['device']}，语义可能丢失[/yellow]")
        console.print(f"[dim]已写入 {target}[/dim]")
    if not summary["pass"]:
        raise typer.Exit(code=1)


@app.command()
def group(
    case: str = typer.Argument(..., help="案例目录，例如 cases/practice-555"),
    as_json: bool = typer.Option(False, "--json", help="只打印 JSON"),
) -> None:
    """按网表把器件聚成功能块，写 cases/<案例>/modules.json（PCB 与原理图共用）。"""
    from .ir import IR

    case_dir = Path(case)
    ir_path = case_dir / "ir.json"
    if not ir_path.exists():
        console.print(f"[red]找不到 {ir_path}[/red]")
        raise typer.Exit(code=2)
    modules = grouping_mod.build(IR.load(ir_path))
    payload = {
        "case": case_dir.name,
        "modules": [m.as_dict() for m in modules],
        "order": grouping_mod.order_refs(modules),
    }
    target = case_dir / "modules.json"
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    if as_json:
        console.print_json(json.dumps(payload, ensure_ascii=False))
    else:
        table = Table(title=f"功能分块 · {case_dir.name}（{len(modules)} 块）")
        table.add_column("模块")
        table.add_column("器件")
        for m in modules:
            table.add_row(m.name, "、".join(m.refs))
        console.print(table)
        console.print(f"[dim]已写入 {target}[/dim]")


def _project_dir_from_case(case: Path) -> Path | None:
    """案例目录下的 eda.json 记录 .eprj3 路径，据此推出工程目录。"""
    config = case / "eda.json"
    if not config.exists():
        return None
    data = json.loads(config.read_text(encoding="utf-8"))
    eprj3 = data.get("eprj3")
    if not eprj3:
        return None
    path = Path(eprj3)
    if not path.is_absolute():
        path = Path(__file__).resolve().parents[2] / path
    return path.parent


@app.command()
def revise(
    case: str = typer.Argument(..., help="案例目录，读 ir.json 做受控改版"),
    revision: str = typer.Argument("", help="修订文件，相对案例目录，例如 revisions/REV-01.json；配合 --history/--restore 时可省略"),
    write: bool = typer.Option(False, "--write", help="把改版结果写回 ir.json（备份并记录修订链 / 恢复版本时写回）"),
    sync: bool = typer.Option(False, "--sync", help="把改参数/换料号写回已打开的 EDA 工程"),
    session: str = typer.Option("", "--session", "-s", help="EDA 会话 id；--sync 时必需"),
    history: bool = typer.Option(False, "--history", help="列出修订链历史（只读）"),
    restore: str = typer.Option("", "--restore", help="恢复到修订链版本：REV-id 或 base（加 --write 才写回 ir.json）"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """增量改版 v2：应用修订 → 继承锁/检查引脚锁 → 算影响 → 写回并记录修订链；支持 --history / --restore。"""
    case_path = Path(case)
    if history and restore:
        console.print("[red]--history 与 --restore 不能同时使用[/red]")
        raise typer.Exit(code=2)
    if (history or restore) and revision:
        console.print("[red]--history / --restore 不接受 revision 文件参数[/red]")
        raise typer.Exit(code=2)
    if history or restore:
        if sync:
            console.print("[red]--sync 只能配合修订文件使用[/red]")
            raise typer.Exit(code=2)
        try:
            if history:
                report = revise_mod.chain_history(case_path)
            else:
                report = revise_mod.restore_revision(case_path, restore, write=write)
        except revise_mod.RevisionError as exc:
            console.print(f"[red]{exc}[/red]")
            raise typer.Exit(code=1)
        if as_json:
            console.print_json(json.dumps(report, ensure_ascii=False))
        elif history:
            table = Table(title=f"修订链 · {report['case']}")
            table.add_column("序号")
            table.add_column("修订")
            table.add_column("基于")
            table.add_column("统计")
            table.add_column("锁(refs/nets/pins/board)")
            table.add_column("快照")
            for entry in report.get("entries") or []:
                locked = entry.get("locked") or {}
                snap_ok = "OK" if entry.get("afterExists") else "缺失"
                table.add_row(
                    str(entry.get("seq")), str(entry.get("id")), str(entry.get("base")),
                    json.dumps(entry.get("stats") or {}, ensure_ascii=False),
                    f"{len(locked.get('refs') or [])}/{len(locked.get('nets') or [])}/{len(locked.get('pins') or [])}/{bool(locked.get('board_mm'))}",
                    snap_ok,
                )
            console.print(table)
            if not report.get("exists"):
                console.print("[dim]尚无修订链记录（chain.json 不存在）[/dim]")
            console.print(f"当前版本：{report.get('current') or 'base'}")
            console.print(f"当前生效锁：{json.dumps(report.get('locked') or {}, ensure_ascii=False)}")
        else:
            table = Table(title=f"恢复版本 · {report['case']}")
            table.add_column("项")
            table.add_column("值")
            table.add_row("目标版本", str(report["target"]))
            table.add_row("恢复前当前版本", str(report["currentBefore"]))
            table.add_row("快照", str(report["snapshot"]))
            table.add_row("统计", json.dumps(report["stats"], ensure_ascii=False))
            table.add_row("生效锁", json.dumps(report["locked"], ensure_ascii=False))
            table.add_row("写回 ir.json", "是" if report["written"] else "否（预览，加 --write 才写回）")
            console.print(table)
        return

    if not revision:
        console.print("[red]缺少 revision 文件参数；查看修订链用 --history，恢复版本用 --restore <REV-id|base>[/red]")
        raise typer.Exit(code=2)
    rev_path = Path(revision)
    if not rev_path.is_absolute():
        rev_path = case_path / revision
    if sync and not session:
        console.print("[red]--sync 需要 --session：要写回哪个已打开的工程必须说清楚[/red]")
        raise typer.Exit(code=1)
    try:
        report = revise_mod.run(case_path, rev_path, write=write, session=session if sync else None)
    except revise_mod.RevisionError as exc:
        console.print(f"[red]改版被拒绝：{exc}[/red]")
        raise typer.Exit(code=1)
    except Exception as exc:  # noqa: BLE001
        console.print(f"[red]改版失败：{exc}[/red]")
        raise typer.Exit(code=1)

    if as_json:
        console.print_json(json.dumps(report, ensure_ascii=False))
    else:
        table = Table(title=f"增量改版 · {report['revision']}")
        table.add_column("项")
        table.add_column("值")
        table.add_row("修订原因", report["reason"][:60])
        table.add_row("改参数", str(len(report["valuesChanged"])))
        table.add_row("换料号", str(len(report["partsChanged"])))
        table.add_row("板框", (f"{report['board']['from']} → {report['board']['to']}" if report["board"] else "不变"))
        table.add_row("网络变化", str(len(report["netsChanged"])))
        table.add_row("锁冲突", str(len(report["lockedViolations"])))
        chain = report.get("chain") or {}
        table.add_row("有效锁", json.dumps(report.get("lockedEffective") or {}, ensure_ascii=False))
        console.print(table)
        for item in report["valuesChanged"][:8]:
            console.print(f"  · {item['ref']}：{item['from']} → {item['to']}")
        for item in report["partsChanged"][:8]:
            console.print(f"  · {item['ref']}：{item['from']} → {item['to']}")
        for line in report["lockedViolations"]:
            console.print(f"[red]  · 锁冲突：{line}[/red]")
        if report["needsReverify"]:
            console.print("[yellow]需要复验：[/yellow]" + "；".join(report["needsReverify"]))
        if "edaSync" in report:
            done = report["edaSync"].get("done") or []
            failed = report["edaSync"].get("failed") or []
            console.print(f"[dim]已写回 EDA：{len(done)} 项，失败 {len(failed)} 项（落盘 {report['edaSync'].get('persist')}）[/dim]")
        if chain.get("drift"):
            console.print(f"[yellow]⚠ {chain.get('driftNote')}[/yellow]")
        if chain.get("applied"):
            console.print(f"[dim]已记录修订链：seq {chain.get('seq')}（共 {chain.get('entries')} 条，当前 {report['revision']}）[/dim]")
        if report.get("written"):
            console.print("[green]已写回 ir.json（旧版本备份与修订链在 revisions/）[/green]")
        else:
            console.print("[dim]未写盘（加 --write 才落盘）[/dim]")
    if not report["pass"]:
        raise typer.Exit(code=1)
@app.command()
def layout(
    case: str = typer.Argument(..., help="案例目录，读 ir.json 做原理图排版"),
    session: str = typer.Option(..., "--session", "-s", help="EDA 会话 id"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """原理图排版：分模块（框+中文说明）、全部落在 A4 内、清掉旧导线/文字/标签。"""
    try:
        report = schlayout_mod.run(case, session)
    except Exception as exc:  # noqa: BLE001
        console.print(f"[red]排版失败：{exc}[/red]")
        raise typer.Exit(code=1)
    if as_json:
        console.print_json(json.dumps(report, ensure_ascii=False))
    else:
        for pg in report.get("pages") or []:
            table = Table(title=f"原理图排版 · {report['case']} · {pg['page']}")
            table.add_column("项")
            table.add_column("值")
            table.add_row("器件 / 间距 / 列数 / 模块", f"{pg['refs']} / {pg['gap']} / {pg['cols']} / {pg['blocks']}")
            table.add_row("移动器件", str(pg['moved']))
            table.add_row("模块框 / 标题文字", f"{pg['rects']} / {pg['texts']}")
            table.add_row("直连导线 计划/建成", f"{pg.get('wiresPlanned')} / {pg.get('wiresCreated')}")
            table.add_row("清旧 标签/导线/文字/框", json.dumps(pg.get("cleaned") or {}, ensure_ascii=False))
            table.add_row("器件包围盒", json.dumps(pg.get("bbox") or {}, ensure_ascii=False))
            table.add_row("在图内 / 重叠 / 未检查", f"{pg['insideSheet']} / {pg['overlaps']} / {pg['unchecked']}")
            console.print(table)
        console.print("[green]通过[/green]" if report["pass"] else "[red]未通过[/red]")
    if not report["pass"]:
        raise typer.Exit(code=1)


def _parse_board_option(board: str) -> tuple[float, float] | None:
    if not board:
        return None
    try:
        width_text, height_text = board.lower().replace("*", "x").split("x")
        return (float(width_text), float(height_text))
    except ValueError:
        console.print(f"[red]--board 格式应为 40x30，收到 {board!r}[/red]")
        raise typer.Exit(code=2)


@app.command()
def run(
    wish: str = typer.Argument("", help="一句话需求（新案例时提供；已有 ir.json 的案例可省略，自动续跑）"),
    case: str = typer.Option("", "--case", "-c", help="案例目录，例如 cases/env-monitor；新案例也可作为输出目录"),
    session: str = typer.Option("", "--session", "-s", help="EDA 会话 id；不填则按案例工程自动发现"),
    board: str = typer.Option("", "--board", help="板框尺寸 mm，例如 40x30；不填则取 ir.json 的 board_mm"),
    start: str = typer.Option("", "--from", help="从指定阶段开始：plan/map/group/place/repair/layout/schematic/pcb/verify"),
    end: str = typer.Option("verify", "--to", help="执行到指定阶段为止"),
    retries: int = typer.Option(0, "--retries", help="阶段异常时最多重试次数（0-3；plan/place 不重试）"),
    auto_fix: bool = typer.Option(False, "--auto-fix", help="有界自动修复：原理图失败重跑一次；PCB 规则启用失败时回退传统布局重试一次"),
    cols: int = typer.Option(6, "--cols", help="place 摆放列数"),
    dry_run: bool = typer.Option(False, "--dry-run", help="只显示将执行的阶段，不调用模型/EDA"),
    as_json: bool = typer.Option(False, "--json", help="只打印 JSON"),
) -> None:
    """统一编排：一句话或已有案例 → 映射→摆放/修复→排版→原理图→PCB→验收。"""
    if not case:
        console.print("[red]缺少 --case：请给出案例目录，例如 --case cases/env-monitor[/red]")
        raise typer.Exit(code=2)
    size = _parse_board_option(board)
    try:
        report = orchestrator_mod.run_pipeline(
            case, wish=wish or None, session=session or None, board_mm=size,
            start=start or None, end=end, retries=retries, cols=cols, dry_run=dry_run,
            auto_fix=auto_fix,
        )
    except (ValueError, FileNotFoundError) as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=2)
    except Exception as exc:  # noqa: BLE001
        console.print(f"[red]编排失败：{exc}[/red]")
        raise typer.Exit(code=1)

    if as_json:
        console.print_json(json.dumps(report, ensure_ascii=False))
    else:
        title = f"统一编排 · {report['case']}" + ("（dry-run）" if report.get("dryRun") else "")
        table = Table(title=title)
        table.add_column("阶段")
        table.add_column("状态")
        table.add_column("耗时(ms)", justify="right")
        table.add_column("摘要")
        for item in report.get("stages") or []:
            status = item.get("status")
            if status == "passed":
                label = "[green]passed[/green]"
            elif status in ("failed", "error"):
                label = f"[red]{status}[/red]"
            else:
                label = f"[dim]{status}[/dim]"
            detail = item.get("error") or json.dumps(item.get("summary") or {}, ensure_ascii=False)
            table.add_row(str(item.get("name")), label, str(item.get("durationMs", "-")), detail[:100])
        console.print(table)
        if report.get("dryRun"):
            console.print("[dim]dry-run：未调用模型/EDA，也未写报告[/dim]")
        else:
            if report.get("reportPath"):
                console.print(f"[dim]报告：{report['reportPath']}[/dim]")
            if report.get("failedStage"):
                console.print(f"[red]失败阶段：{report['failedStage']}[/red]")
            for action in report.get("nextActions") or []:
                console.print(f"[yellow]下一步：{action}[/yellow]")
            if report.get("pass"):
                console.print("[green]统一编排通过[/green]")
            else:
                console.print("[red]统一编排未通过[/red]")
    if not report.get("pass"):
        raise typer.Exit(code=1)


@app.command()
def verify(
    case: str = typer.Argument(..., help="案例目录，例如 cases/env-monitor"),
    as_json: bool = typer.Option(False, "--json", help="只打印 JSON"),
) -> None:
    """统一验证：IR/映射/电气预检(I2C上拉/去耦/电源地)/工程文件/原理图逐引脚/排版/PCB/制造文件。"""
    try:
        report = verify_mod.verify_case(case)
    except FileNotFoundError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=2)
    except Exception as exc:  # noqa: BLE001
        console.print(f"[red]验证失败：{exc}[/red]")
        raise typer.Exit(code=1)

    if as_json:
        console.print_json(json.dumps(report, ensure_ascii=False))
    else:
        table = Table(title=f"统一验证 · {report['case']}")
        table.add_column("检查项")
        table.add_column("结果")
        table.add_column("说明")
        for item in report.get("checks") or []:
            mark = "[green]OK[/green]" if item.get("ok") else "[red]FAIL[/red]"
            table.add_row(str(item.get("title") or item.get("id")), mark, str(item.get("detail") or ""))
        console.print(table)
        if report.get("reportPath"):
            console.print(f"[dim]报告：{report['reportPath']}[/dim]")
        for action in report.get("nextActions") or []:
            console.print(f"[yellow]下一步：{action}[/yellow]")
        if report.get("pass"):
            console.print("[green]统一验证通过[/green]")
        else:
            console.print("[red]统一验证未通过[/red]")
    if not report.get("pass"):
        raise typer.Exit(code=1)


@app.command()
def review(
    case: str = typer.Argument(..., help="案例目录，例如 cases/env-monitor"),
    fix: bool = typer.Option(False, "--fix", help="自动执行可自动修复项（如按 stackupModel 重算 impedanceDesign）"),
    as_json: bool = typer.Option(False, "--json", help="只打印 JSON"),
) -> None:
    """打板前自动复核：BOM/叠层阻抗/DRC 规则/制造文件/电气风险 → 阻断项 / 可自动修复 / 需用户决策。"""
    try:
        report = review_mod.review_case(case, auto_fix=fix)
    except FileNotFoundError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=2)
    except Exception as exc:  # noqa: BLE001
        console.print(f"[red]复核失败：{exc}[/red]")
        raise typer.Exit(code=1)
    if as_json:
        console.print_json(json.dumps(report, ensure_ascii=False))
    else:
        summary = report.get("summary") or {}
        table = Table(title=f"打板前复核 · {report['case']}")
        table.add_column("级别")
        table.add_column("类别")
        table.add_column("处理")
        table.add_column("说明")
        marks = {"blocker": "[red]阻断[/red]", "warning": "[yellow]警告[/yellow]", "info": "[dim]提示[/dim]"}
        for item in report.get("items") or []:
            act = {"auto_fix": "自动修复", "user_decision": "需确认", "none": "-"}.get(str(item.get("action")), "")
            table.add_row(marks.get(str(item.get("severity")), ""), str(item.get("category")), act, str(item.get("title")))
        console.print(table)
        console.print(
            f"阻断 {summary.get('blockers', 0)}、警告 {summary.get('warnings', 0)}、提示 {summary.get('info', 0)}；"
            f"可自动修复 {summary.get('autoFixable', 0)}、需用户决策 {summary.get('needsUserDecision', 0)}"
        )
        if report.get("autoFixesApplied"):
            console.print(f"[green]已执行自动修复：{report['autoFixesApplied']}[/green]")
        if report.get("reportPath"):
            console.print(f"[dim]报告：{report['reportPath']}[/dim]")
    if not report.get("pass"):
        raise typer.Exit(code=1)


@app.command("open-project")
def open_project_cmd(
    project: str = typer.Argument(..., help=".eprj3 文件或工程目录"),
    headless: bool = typer.Option(False, "--headless", help="隐藏窗口打开"),
) -> None:
    """打开/复用一个工程会话：已有活着的同路径会话直接复用，减少启动等待。"""
    try:
        res = session_mod.open_project(project, headless=headless)
    except Exception as exc:  # noqa: BLE001
        console.print(f"[red]打开失败：{exc}[/red]")
        raise typer.Exit(code=1)
    console.print_json(json.dumps(res, ensure_ascii=False))


@app.command("stop-service")
def stop_service_cmd() -> None:
    """停止 EDA 服务（对应 lceda-pro stop）。"""
    try:
        res = session_mod.stop_service()
    except Exception as exc:  # noqa: BLE001
        console.print(f"[red]停止失败：{exc}[/red]")
        raise typer.Exit(code=1)
    console.print_json(json.dumps(res, ensure_ascii=False))


@app.command("experience")
def experience_cmd(
    search: str = typer.Option("", "--search", help="逗号分隔位号，按相似度检索"),
    limit: int = typer.Option(10, "--limit", help="显示记录条数"),
    kind: str = typer.Option("layout", "--kind", help="layout（原理图排版）或 pcb（PCB 布局）"),
) -> None:
    """查看/检索经验记忆：layout 用 experience/layout.json，pcb 用 experience/pcb.json。"""
    kind_norm = kind.strip().lower()
    if kind_norm not in ("layout", "pcb"):
        console.print(f"[red]--kind 只能是 layout 或 pcb，收到 {kind!r}[/red]")
        raise typer.Exit(code=2)
    store = exp_mod.default_pcb_path() if kind_norm == "pcb" else None
    if search:
        refs = [s.strip() for s in search.replace("，", ",").split(",") if s.strip()]
        recs = exp_mod.find_similar(refs, top=limit, path=store)
    else:
        recs = exp_mod.list_records(limit=limit, path=store)
    if kind_norm == "pcb":
        table = Table(title="PCB 布局经验记忆")
        for col in ("时间", "案例", "相似度", "板框", "gap", "簇数", "near(计划/落位)", "飞线/DRC", "通过"):
            table.add_column(col)
        for r in recs:
            near = r.get("near") or {}
            board = r.get("boardMm") or []
            board_text = f"{board[0]}x{board[1]}" if isinstance(board, list) and len(board) == 2 else "-"
            table.add_row(
                str(r.get("recordedAt", ""))[:19], str(r.get("case", "")),
                str(r.get("similarity", "")), board_text, str(r.get("gapMil", "-")),
                str(r.get("clusters", "-")),
                f"{near.get('planned', '-')}/{near.get('placed', '-')}",
                f"{r.get('ratlines', '-')}/{r.get('drc', '-')}",
                "是" if r.get("pass") else "否",
            )
    else:
        table = Table(title="排版经验记忆")
        for col in ("时间", "案例", "页", "相似度", "gap/cols", "near", "通过"):
            table.add_column(col)
        for r in recs:
            near = r.get("near") or {}
            table.add_row(str(r.get("recordedAt", ""))[:19], str(r.get("case", "")), str(r.get("page", "")),
                          str(r.get("similarity", "")), f"{r.get('gap')}/{r.get('cols')}",
                          f"{near.get('passed', '-')}/{near.get('total', '-')}", "是" if r.get("pass") else "否")
    console.print(table)


if __name__ == "__main__":
    app()
