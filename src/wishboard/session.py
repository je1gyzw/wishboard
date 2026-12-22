"""EDA 会话发现：不让人手抄 sessionId。

lceda-pro session list 的返回里，status 只是参考（历史版本没有可靠状态），
所以这里以「能挑出一个能用的」为目标，而不是严格校验。
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .env import _find_cli


class SessionError(RuntimeError):
    """找不到可用会话，或指定会话无效。"""


@dataclass
class Session:
    session_id: str
    origin: str
    status: str
    path: str
    headless: bool

    @property
    def alive(self) -> bool:
        return self.status.lower() in ("alive", "open", "")

    def short(self) -> str:
        kind = "用户窗口" if self.origin == "user" else "CLI 窗口"
        where = Path(self.path).name if self.path else "无工程"
        return f"{self.session_id[:8]}… {kind} {where}"


def list_sessions() -> list[Session]:
    exe = _find_cli()
    if not exe:
        raise SessionError("找不到 lceda-pro，请安装嘉立创EDA 专业版")
    done = subprocess.run([exe, "session", "list"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
    raw = (done.stdout or "") + (done.stderr or "")
    start = raw.find("{")
    if start < 0:
        raise SessionError(f"session list 没有返回 JSON：{raw.strip()[:200]}")
    try:
        payload = json.loads(raw[start:])
    except json.JSONDecodeError as exc:
        raise SessionError(f"session list 返回无法解析：{exc}") from exc
    sessions = []
    for item in payload.get("value") or []:
        sessions.append(Session(
            session_id=str(item.get("sessionId", "")),
            origin=str(item.get("origin", "")),
            status=str(item.get("status", "")),
            path=str(item.get("path") or ""),
            headless=bool(item.get("headless", False)),
        ))
    return sessions


def _path_matches(session_path: str, project_dir: Path | None) -> bool:
    if project_dir is None or not session_path:
        return False
    try:
        return Path(session_path).resolve().is_relative_to(project_dir.resolve())
    except (OSError, ValueError):
        return False


def resolve(session: str | None = None, project_dir: str | Path | None = None) -> str:
    """决定用哪个会话：显式给的优先，其次路径匹配的用户窗口，最后任意活着的。"""
    # 显式给的直接信任：真正无效时 CLI 会以 SESSION_NOT_FOUND 明确报错，
    # 这里再校验一遍只会让离线单测依赖真机。
    if session:
        return session

    target = Path(project_dir).resolve() if project_dir else None

    sessions = list_sessions()
    alive = [s for s in sessions if s.alive]

    if not alive:
        raise SessionError("没有活着的 EDA 会话。请先在嘉立创EDA 专业版里打开工程（或执行 lceda-pro open --path <工程>）")

    if target is not None:
        for prefer_user in (True, False):
            for item in alive:
                if (item.origin == "user") != prefer_user:
                    continue
                if _path_matches(item.path, target):
                    return item.session_id
        # 指定了工程却没有任何会话打开它：宁可报错，也不能退回到"别人的板子"
        listing = "、".join(s.short() for s in alive)
        raise SessionError(
            f"没有会话打开 {target.name}（当前活着：{listing}）。请在客户端切换到该工程后重试。"
        )

    for item in alive:
        if item.origin == "user":
            return item.session_id
    return alive[0].session_id


def _parse_payload(raw: str) -> dict | None:
    text = raw.strip()
    start = text.find("{")
    if start < 0:
        return None
    try:
        payload = json.loads(text[start:])
    except json.JSONDecodeError:
        return None
    return payload if isinstance(payload, dict) else None


def open_project(project_path: str | Path, *, headless: bool = False, timeout: int = 180) -> dict:
    """打开/复用一个工程会话：已有活着的同路径会话就直接复用，否则调用 lceda-pro open。"""
    exe = _find_cli()
    if not exe:
        raise SessionError("找不到 lceda-pro，请安装嘉立创EDA 专业版")
    target = Path(project_path)
    if target.is_dir():
        candidates = sorted(target.glob("*.eprj3"))
        if candidates:
            target = candidates[0]
    target = target.resolve()
    try:
        for item in list_sessions():
            if item.alive and _path_matches(item.path, target):
                return {"sessionId": item.session_id, "reused": True, "path": item.path, "headless": item.headless}
    except SessionError:
        pass
    cmd = [exe, "open", "--path", str(target)]
    if headless:
        cmd.append("--headless")
    done = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    raw = (done.stdout or "") + (done.stderr or "")
    payload = _parse_payload(raw)
    if not payload or not payload.get("ok"):
        err = (payload or {}).get("error") or {}
        raise SessionError(f"open 失败：{err.get('code', 'UNKNOWN')}: {(err.get('message') or raw.strip())[:200]}")
    value = payload.get("value") or {}
    sid = str(value.get("sessionId") or "")
    if not sid:
        raise SessionError("open 没有返回 sessionId")
    return {"sessionId": sid, "reused": False, "path": str(value.get("path") or target),
            "headless": bool(value.get("headless", headless))}


def stop_service(*, timeout: int = 60) -> dict:
    """停止 EDA 服务（对应 lceda-pro stop）。"""
    exe = _find_cli()
    if not exe:
        raise SessionError("找不到 lceda-pro，请安装嘉立创EDA 专业版")
    done = subprocess.run([exe, "stop"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    raw = (done.stdout or "") + (done.stderr or "")
    payload = _parse_payload(raw)
    if not payload or not payload.get("ok"):
        err = (payload or {}).get("error") or {}
        raise SessionError(f"stop 失败：{err.get('code', 'UNKNOWN')}: {(err.get('message') or raw.strip())[:200]}")
    return {"ok": True, "value": payload.get("value")}
