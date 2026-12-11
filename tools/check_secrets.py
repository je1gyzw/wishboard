"""提交前自检：暂存区里不能出现密钥文件或密钥值。

用法：
    python tools/check_secrets.py            # 检查暂存区（git add 之后）
    python tools/check_secrets.py --all      # 检查全部被跟踪文件

退出码：0 干净；1 发现可疑内容（会打印文件名与行号，**不打印值**）。
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUSPICIOUS_NAMES = (".env", "secret", "token", "credential", ".key", "id_rsa", "password")
# 白名单：模板文件与自检脚本本身（否则脚本会误报自己）
ALLOWED_EXCEPTIONS = (".env.example", "tools/check_secrets.py")


def _git(*args: str) -> str:
    done = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    return done.stdout or ""


def _secret_values() -> list[str]:
    env = ROOT / ".env"
    if not env.exists():
        return []
    values = []
    for line in env.read_text(encoding="utf-8", errors="replace").splitlines():
        if "=" not in line or line.strip().startswith("#"):
            continue
        key, value = line.split("=", 1)
        if any(tag in key.upper() for tag in ("KEY", "TOKEN", "SECRET")) and len(value.strip()) >= 16:
            values.append(value.strip())
    return values


def main() -> int:
    check_all = "--all" in sys.argv
    if check_all:
        files = [f for f in _git("ls-files").splitlines() if f.strip()]
    else:
        files = [f for f in _git("diff", "--cached", "--name-only").splitlines() if f.strip()]

    problems: list[str] = []
    for name in files:
        low = name.lower()
        if any(low.endswith(exception) for exception in ALLOWED_EXCEPTIONS):
            continue
        if any(tag in low for tag in SUSPICIOUS_NAMES):
            problems.append(f"{name}: 文件名像密钥文件")

    secrets = _secret_values()
    for name in files:
        path = ROOT / name
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for value in secrets:
            if value and value in text:
                problems.append(f"{name}: 含 .env 里的密钥值")

    if problems:
        print("发现可疑内容（未打印任何值）：")
        for item in problems:
            print("  -", item)
        return 1
    print(f"检查 {len(files)} 个文件，未发现密钥文件或密钥值")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
