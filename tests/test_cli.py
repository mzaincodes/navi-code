import json
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from navi_code.cli import main


def test_init_creates_config(sample_root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["init", str(sample_root)]) == 0
    assert (sample_root / ".navi-code" / "project.toml").is_file()
    assert (sample_root / ".navi-code" / ".gitignore").read_text() == "cache/\n"
    assert main(["init", str(sample_root)]) == 1  # refuses to overwrite
    assert "already exists" in capsys.readouterr().err


def test_index_and_doctor(sample_root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["index", str(sample_root)]) == 0
    assert "Done: 4 source files" in capsys.readouterr().out
    assert (sample_root / ".navi-code" / "cache" / "symbols-v1.json").is_file()
    assert main(["doctor", str(sample_root)]) == 0
    out = capsys.readouterr().out
    assert "python (2 files)" in out and "typescript (2 files)" in out


def test_missing_project_is_a_clean_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["index", str(tmp_path / "missing")]) == 1
    assert "error: Project folder does not exist" in capsys.readouterr().err


@pytest.mark.parametrize("bad_project", [False, True])
def test_serve_over_stdio(sample_root: Path, bad_project: bool) -> None:
    """Start the real server process and speak raw MCP JSON-RPC to it over stdin/stdout.

    With a wrong --project the server must still start and answer (it used to exit at once).
    """
    project_args = ["--project", "/path/to/your/project" if bad_project else str(sample_root)]
    messages = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "t", "version": "1"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "find_symbol", "arguments": {"name_path_pattern": "UserService"}},
        },
    ]
    if bad_project:  # the agent opens the real project first
        messages.insert(
            2,
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "activate_project", "arguments": {"project_path": str(sample_root)}},
            },
        )
    proc = subprocess.Popen(
        [sys.executable, "-m", "navi_code", "serve", *project_args, "--context", "claude-code"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    killer = threading.Timer(60, proc.kill)  # never hang the test suite
    killer.start()
    try:
        assert proc.stdin is not None and proc.stdout is not None
        responses: dict[int, dict] = {}
        for message in messages:
            proc.stdin.write(json.dumps(message) + "\n")
            proc.stdin.flush()
            if "id" in message:  # like a real client: wait for the answer before going on
                while message["id"] not in responses:
                    line = proc.stdout.readline()
                    assert line, "server closed its output"
                    reply = json.loads(line)
                    if "id" in reply:
                        responses[reply["id"]] = reply
        proc.stdin.close()
        assert proc.wait(timeout=30) == 0
    finally:
        killer.cancel()
        if proc.poll() is None:
            proc.kill()
    assert responses[1]["result"]["serverInfo"]["name"] == "navi-code"
    text = responses[2]["result"]["content"][0]["text"]
    assert "app/services.py  Class UserService  L4-15" in text
