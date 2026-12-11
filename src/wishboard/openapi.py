"""嘉立创开放平台封装（jlc-openapi-cli）。

设计原则：**不猜接口的请求体**。
这里只提供可验证的三件事——CLI 在不在、密钥配没配、任意接口透传；
具体的字段形状等拿到密钥后，用 openapi 子命令现场打出来再固化。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

CLI_NAME = "jlc-openapi-cli"
ENV_KEYS = ("JLC_OPENAPI_APP_ID", "JLC_OPENAPI_ACCESS_KEY", "JLC_OPENAPI_SECRET_KEY")
# CLI 默认只找 ./jlc-openapi-config.json 和 ~/.jlc-openapi-config.json；
# 实测 init 可能写成不带点的那份，所以三种都试。
CONFIG_PATHS = (
    Path("jlc-openapi-config.json"),
    Path.home() / ".jlc-openapi-config.json",
    Path.home() / "jlc-openapi-config.json",
)
REQUIRED_FIELDS = ("appId", "ak", "sk")


class OpenApiError(RuntimeError):
    """开放平台调用失败。hint 给出下一步该做什么，而不是只说错误。"""

    def __init__(self, message: str, *, code: str = "", hint: str = "") -> None:
        self.code = code
        self.hint = hint
        super().__init__(message)


def cli_path() -> str | None:
    return shutil.which(CLI_NAME)


def available() -> bool:
    return cli_path() is not None


def config_file() -> Path | None:
    for path in CONFIG_PATHS:
        if path.exists():
            return path
    return None


def config_credentials(path: Path) -> bool:
    """只判断必需字段是否非空，不返回、不打印任何值。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return False
    return all(str(data.get(name, "")).strip() for name in REQUIRED_FIELDS)


def credentials_present() -> bool:
    """配置文件或环境变量任一齐全即可；不读取、不打印密钥内容。"""
    path = config_file()
    if path is not None and config_credentials(path):
        return True
    return all(os.environ.get(key) for key in ENV_KEYS)


def _run(args: list[str], *, timeout: int = 60) -> tuple[int, str]:
    exe = cli_path()
    if not exe:
        raise OpenApiError(
            "找不到 jlc-openapi-cli，先 npm i -g jlc-openapi-cli",
            code="CLI_MISSING",
            hint="npm install -g jlc-openapi-cli",
        )
    done = subprocess.run([exe, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    return done.returncode, (done.stdout or "") + (done.stderr or "")


def list_endpoints() -> list[dict]:
    """离线接口目录，不需要密钥。"""
    code, out = _run(["list", "--json"])
    if code not in (0, 1):
        raise OpenApiError(f"list 失败（退出码 {code}）：{out.strip()[:300]}", code="LIST_FAILED")
    try:
        return json.loads(out).get("endpoints", [])
    except json.JSONDecodeError as exc:
        raise OpenApiError(f"接口目录不是合法 JSON：{exc}", code="LIST_BAD_JSON") from exc


def call(path: str, body: dict, *, timeout: int = 60) -> dict:
    """透传调用。body 走临时文件，避开 PowerShell 内联 JSON 的引号地狱。"""
    if not credentials_present():
        raise OpenApiError(
            "开放平台密钥未配置",
            code="NO_CREDENTIALS",
            hint="在 open.jlc.com 建应用并开通业务线，然后在本机执行 jlc-openapi-cli init（交互输入）",
        )
    with tempfile.TemporaryDirectory(prefix="jlc-body-") as tmp:
        body_file = Path(tmp) / "body.json"
        body_file.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
        args = [path, "--json-file", str(body_file), "--compact"]
        config = config_file()
        if config is not None:
            args = ["--config", str(config), *args]
        code, out = _run(args, timeout=timeout)
    text = out.strip()
    if code == 0:
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return {"raw": text}
    hint = ""
    if "403" in text or "权限" in text:
        hint = "403 通常是应用没勾选对应业务线（商城/SMT/PCB），不是密钥错"
    raise OpenApiError(f"{path} 调用失败（退出码 {code}）：{text[:300]}", code=f"EXIT_{code}", hint=hint)
