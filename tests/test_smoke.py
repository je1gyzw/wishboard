from typer.testing import CliRunner

from wishboard import __version__
from wishboard.cli import app
from wishboard.env import detect, probe_python

runner = CliRunner()


def test_version_command() -> None:
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 0
    assert __version__ in result.output


def test_doctor_never_raises() -> None:
    result = runner.invoke(app, ["doctor"])
    assert result.exit_code in (0, 1)
    assert "环境自检" in result.output


def test_python_probe_ok() -> None:
    assert probe_python().ok is True


def test_detect_returns_all_probes() -> None:
    report = detect()
    assert [p.name for p in report.probes] == ["python", "git", "嘉立创EDA CLI", "嘉立创开放平台"]
