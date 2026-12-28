from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

AGENTS_DIR = Path(__file__).resolve().parent
load_dotenv(AGENTS_DIR.parent / ".env")


def main() -> int:
    env = os.environ.copy()
    env.setdefault("PYTHONUNBUFFERED", "1")

    proc_b = subprocess.Popen([sys.executable, str(AGENTS_DIR / "agent_b.py")], env=env)
    proc_c = subprocess.Popen([sys.executable, str(AGENTS_DIR / "agent_c.py")], env=env)

    # Give B and C a moment to register and pass platform verification before A discovers them
    time.sleep(2.5)
    proc_a = subprocess.run([sys.executable, str(AGENTS_DIR / "agent_a.py")], env=env)

    for proc in (proc_b, proc_c):
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()

    return proc_a.returncode


if __name__ == "__main__":
    raise SystemExit(main())
