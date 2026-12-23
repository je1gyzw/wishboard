import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_mcp_cli_stdio_end_to_end() -> None:
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {
            "jsonrpc": "2.0", "id": 3, "method": "tools/call",
            "params": {"name": "wishboard_experience", "arguments": {"kind": "layout", "limit": 1}},
        },
    ]
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    done = subprocess.run(
        [sys.executable, "-m", "wishboard.cli", "mcp"],
        input="\n".join(json.dumps(item, ensure_ascii=False) for item in requests) + "\n",
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=str(ROOT), env=env, timeout=30,
    )
    assert done.returncode == 0, done.stderr[:500]
    lines = [json.loads(line) for line in done.stdout.splitlines() if line.strip()]
    assert len(lines) == 3
    assert lines[0]["result"]["serverInfo"]["name"] == "wishboard"
    names = [tool["name"] for tool in lines[1]["result"]["tools"]]
    assert len(names) == 14 and "wishboard_run" in names and "wishboard_verify" in names
    result = lines[2]["result"]
    assert result["isError"] is False
    env_payload = result["structuredContent"]
    assert env_payload["ok"] is True and env_payload["stage"] == "experience"
