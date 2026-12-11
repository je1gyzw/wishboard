"""环境探测：Python / git / 嘉立创EDA 专业版 CLI。

只做探测，不安装、不启动客户端；结论写进 doctor 的输出，供后续步骤判断能否继续。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

MIN_PYTHON = (3, 13)


@dataclass
class Probe:
    name: str
    ok: bool
    detail: str
    hint: str = ""


@dataclass
class EnvReport:
    probes: list[Probe] = field(default_factory=list)

    # 开放平台是可选能力，缺它不影响主链路
    OPTIONAL = {"嘉立创开放平台"}

    @property
    def ok(self) -> bool:
        return all(p.ok for p in self.probes if p.name not in self.OPTIONAL)


def _run(cmd: list[str], timeout: int = 20) -> tuple[int, str]:
    try:
        done = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return done.returncode, (done.stdout or done.stderr or "").strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, f"{type(exc).__name__}: {exc}"


def _find_cli() -> str | None:
    """按 环境变量 -> PATH 的顺序找 lceda-pro，找不到返回 None。"""
    for key in ("LCEDA_CLI", "EASYEDA_CLI"):
        value = os.environ.get(key)
        if value and Path(value).exists():
            return value
    for name in ("lceda-pro", "easyeda-pro"):
        found = shutil.which(name)
        if found:
            return found
    return None


def probe_python() -> Probe:
    current = sys.version_info[:2]
    if current >= MIN_PYTHON:
        return Probe("python", True, f"{current[0]}.{current[1]}（需要 >= {MIN_PYTHON[0]}.{MIN_PYTHON[1]}）")
    return Probe(
        "python",
        False,
        f"{current[0]}.{current[1]}",
        f"需要 Python >= {MIN_PYTHON[0]}.{MIN_PYTHON[1]}",
    )


def probe_git() -> Probe:
    exe = shutil.which("git")
    if not exe:
        return Probe("git", False, "未找到", "安装 git 并加入 PATH")
    code, out = _run([exe, "--version"])
    first = out.splitlines()[0] if out else ""
    return Probe("git", code == 0, first or "版本未知")


def probe_eda_cli() -> Probe:
    exe = _find_cli()
    if not exe:
        return Probe(
            "嘉立创EDA CLI",
            False,
            "未找到 lceda-pro / easyeda-pro",
            "安装嘉立创EDA 专业版桌面客户端，或用 LCEDA_CLI 指定可执行文件路径",
        )
    code, out = _run([exe, "--help"])
    if code != 0:
        return Probe("嘉立创EDA CLI", False, f"{exe} 无法执行", "确认客户端版本 >= 4.1.70")
    header = out.splitlines()[0] if out else ""
    return Probe("嘉立创EDA CLI", True, f"{header} @ {exe}")


def probe_openapi() -> Probe:
    """开放平台是可选能力：密钥没配也只是提示，不算失败。"""
    from .openapi import available, credentials_present

    if not available():
        return Probe("嘉立创开放平台", False, "未安装 jlc-openapi-cli", "npm install -g jlc-openapi-cli")
    if not credentials_present():
        return Probe("嘉立创开放平台", False, "CLI 已装，密钥未配置", "在 open.jlc.com 建应用后执行 jlc-openapi-cli init")
    return Probe("嘉立创开放平台", True, "CLI + 密钥就绪")


def detect() -> EnvReport:
    return EnvReport([probe_python(), probe_git(), probe_eda_cli(), probe_openapi()])
