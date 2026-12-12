"""Read-only navigation, bound to this checkout."""

import os
import shutil
import subprocess
from pathlib import Path

root = Path(__file__).resolve().parents[1]
cli = os.getenv("SERENA_CLI") or shutil.which("serena")
if not cli and (root / ".local/serena-cli.txt").is_file():
    cli = (root / ".local/serena-cli.txt").read_text("utf-8-sig").strip()
if not cli:
    raise SystemExit("Set SERENA_CLI")
raise SystemExit(
    subprocess.call(
        [
            cli,
            "start-mcp-server",
            "--project",
            str(root),
            "--transport",
            "stdio",
            "--context",
            "codex",
            "--agent-interface",
            "tools",
            "--enable-web-dashboard",
            "false",
            "--open-web-dashboard",
            "false",
            "--enable-gui-log-window",
            "false",
        ],
        cwd=root,
        env={**os.environ, "SERENA_HOME": str(root / ".local/serena-home"), "PYTHONUTF8": "1"},
    )
)
