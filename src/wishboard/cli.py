"""命令行入口。"""

from __future__ import annotations

import json

import typer
from rich.console import Console
from rich.table import Table

from . import __version__
from .env import detect
from .pcb import run as run_pcb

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
        table.add_row(probe.name, "[green]OK[/green]" if probe.ok else "[red]FAIL[/red]", probe.detail)
    console.print(table)
    if not report.ok:
        for probe in report.probes:
            if not probe.ok and probe.hint:
                console.print(f"[yellow]· {probe.name}：{probe.hint}[/yellow]")
        raise typer.Exit(code=1)


@app.command()
def pcb(
    case: str = typer.Argument(..., help="案例目录，例如 cases/practice-555"),
    session: str = typer.Option(..., "--session", "-s", help="EDA 会话 id（lceda-pro session list 获取）"),
    board: str = typer.Option("", "--board", help="板框尺寸 mm，例如 40x30；不填则取 ir.json 的 board_mm"),
    out: str = typer.Option("", "--out", help="制造文件导出目录；缺省为 <案例>/out"),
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
        report = run_pcb(case, session, board_mm=size, out_dir=out or None)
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


if __name__ == "__main__":
    app()
