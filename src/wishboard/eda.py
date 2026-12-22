"""嘉立创EDA CLI 的薄封装：定位可执行文件、跑一段 invoke、解析统一信封。

这里只做"把一段 JS 送进去、把 JSON 拿出来"，不含任何 PCB 业务逻辑；
业务在 wishboard.pcb 里，便于单测（不需要真机）。
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path


class EdaError(RuntimeError):
    """CLI 调用失败。message 里带 CLI 返回的原始错误码与描述。"""

    def __init__(self, message: str, *, code: str = "") -> None:
        self.code = code
        super().__init__(message)


def find_cli() -> str | None:
    """按 PATH 找 lceda-pro / easyeda-pro。"""
    for name in ("lceda-pro", "easyeda-pro"):
        found = shutil.which(name)
        if found:
            return found
    return None


def run_invoke(session: str, code: str, *, timeout_ms: int = 600_000) -> dict:
    """把 code 作为异步函数体在指定会话里执行，返回它的 value。

    CLI 的 ok 只代表"代码跑了"，所以这里统一按 value 返回；
    代码内主动 throw 会把业务失败变成 EXECUTION_ERROR，这里转成 EdaError。
    """
    cli = find_cli()
    if not cli:
        raise EdaError("找不到 lceda-pro / easyeda-pro，请安装嘉立创EDA 专业版（>= 4.1.70）")
    # 小段代码走 --code 内联（省掉临时文件），大段代码走 --code-file -（stdin），避免 Windows 命令行长度限制
    if len(code) <= 24000:
        cmd = [cli, "invoke", "--session", session, "--code", code, "--timeout", str(timeout_ms)]
        run_kwargs = {}
    else:
        cmd = [cli, "invoke", "--session", session, "--code-file", "-", "--timeout", str(timeout_ms)]
        run_kwargs = {"input": code}
    try:
        done = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout_ms / 1000 + 30, **run_kwargs,
        )
    except subprocess.SubprocessError as exc:
        raise EdaError(f"invoke 无法执行：{exc}") from exc
    raw = (done.stdout or "") + (done.stderr or "")
    payload = _extract_json(raw)
    if payload is None:
        raise EdaError(f"无法解析 CLI 输出（退出码 {done.returncode}）：{raw.strip()[:400]}")
    if not payload.get("ok"):
        error = payload.get("error") or {}
        raise EdaError(
            f"{error.get('code', 'UNKNOWN')}: {(error.get('message') or '').strip()[:400]}",
            code=str(error.get("code", "")),
        )
    return payload.get("value") or {}


def _extract_json(raw: str) -> dict | None:
    """CLI 会混着打印错误文本与 JSON，取最后一个能解析的对象。"""
    text = raw.strip()
    if not text:
        return None
    for candidate in _json_candidates(text):
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict) and "ok" in parsed:
            return parsed
    return None


def _json_candidates(text: str):
    """从后往前找 '{' 起点，逐个尝试。"""
    positions = [i for i, ch in enumerate(text) if ch == "{"]
    for start in reversed(positions):
        yield text[start:]
