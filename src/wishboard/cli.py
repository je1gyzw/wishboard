"""命令行入口。"""

from __future__ import annotations

import typer
from rich.console import Console
from rich.table import Table

from . import __version__
from .env import detect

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


if __name__ == "__main__":
    app()
