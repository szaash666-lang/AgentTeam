#!/usr/bin/env python
"""Integrated entry point: AgentTeam kernel plus the DS-Bot interface.

    python 启动.py
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
KERNEL = ROOT / "内核"
UI = ROOT / "界面" / "app" / "ui"
LAUNCH = KERNEL / "启动.py"


def main() -> int:
    if not LAUNCH.is_file():
        print(f"Kernel launcher not found: {LAUNCH}")
        return 1
    if not (UI / "dist" / "index.html").is_file() and not (UI / "kernel-shell.html").is_file():
        print(f"Interface build not found: {UI}")
        return 1
    env = os.environ.copy()
    env["WDA_SHELL"] = "ds-bot"
    env["WDA_SHELL_DIR"] = str(ROOT / "界面")
    env.setdefault("WDA_SHELL_DIST", str(UI / "dist"))
    args = sys.argv[1:] or ["--open"]
    return subprocess.call(
        [sys.executable, str(LAUNCH), "--no-desktop-launcher", *args],
        cwd=str(KERNEL),
        env=env,
    )


if __name__ == "__main__":
    raise SystemExit(main())
