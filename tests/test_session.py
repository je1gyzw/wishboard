from pathlib import Path

import pytest

from wishboard import session as sess_mod


def mk(sid: str, origin: str = "cli", status: str = "alive", path: str = "", headless: bool = False):
    return sess_mod.Session(session_id=sid, origin=origin, status=status, path=path, headless=headless)


def test_explicit_session_is_trusted(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom():
        raise AssertionError("显式给会话时不应该去列会话")

    monkeypatch.setattr(sess_mod, "list_sessions", boom)
    assert sess_mod.resolve("abc-123") == "abc-123"


def test_prefers_user_window_with_matching_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    project = tmp_path / "proj"
    project.mkdir()
    monkeypatch.setattr(sess_mod, "list_sessions", lambda: [
        mk("cli-1", "cli", "alive", str(project / "a.eprj3")),
        mk("user-1", "user", "alive", str(project / "b.eprj3")),
        mk("other", "user", "alive", "/somewhere/else.eprj3"),
    ])
    assert sess_mod.resolve(None, project) == "user-1"


def test_refuses_when_declared_project_not_open(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """指定了工程却没人打开它时，绝不能退回到"任意活着的会话"——那会改错板子。"""
    monkeypatch.setattr(sess_mod, "list_sessions", lambda: [mk("cli-9", "cli", "alive", "")])
    with pytest.raises(sess_mod.SessionError) as excinfo:
        sess_mod.resolve(None, tmp_path)
    assert "没有会话打开" in str(excinfo.value)


def test_without_project_still_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sess_mod, "list_sessions", lambda: [mk("cli-9", "cli", "alive", "")])
    assert sess_mod.resolve(None) == "cli-9"


def test_ignores_closed_sessions(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sess_mod, "list_sessions", lambda: [
        mk("dead", "cli", "closed"),
        mk("live", "user", "alive"),
    ])
    assert sess_mod.resolve(None) == "live"


def test_no_alive_session_raises_with_action(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sess_mod, "list_sessions", lambda: [mk("dead", "cli", "closed")])
    with pytest.raises(sess_mod.SessionError) as excinfo:
        sess_mod.resolve(None)
    assert "打开工程" in str(excinfo.value)


def test_missing_cli_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sess_mod, "_find_cli", lambda: None)
    with pytest.raises(sess_mod.SessionError) as excinfo:
        sess_mod.list_sessions()
    assert "找不到 lceda-pro" in str(excinfo.value)


def test_short_label_is_readable(monkeypatch: pytest.MonkeyPatch) -> None:
    item = mk("1234567890abcdef", "user", "alive", r"E:\项目二\design\WishBoard-Practice555\WishBoard-Practice555.eprj3")
    label = item.short()
    assert "用户窗口" in label and "WishBoard-Practice555.eprj3" in label
