from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
from dotenv import load_dotenv

AGENTS_DIR = Path(__file__).resolve().parent
load_dotenv(AGENTS_DIR.parent / ".env")


def wait_for_workers(
    server_url: str,
    *,
    expected_b: str,
    expected_c: str,
    timeout_sec: float = 60.0,
) -> None:
    deadline = time.time() + timeout_sec
    with httpx.Client(timeout=15.0) as http:
        while time.time() < deadline:
            try:
                res = http.get(f"{server_url.rstrip('/')}/api/agents")
                if res.status_code == 200:
                    agents = res.json().get("agents", [])
                    verified_names = {
                        a["name"]
                        for a in agents
                        if a.get("status") == "active"
                        and any(c.get("verified") for c in a.get("capabilities", []))
                    }
                    if expected_b in verified_names and expected_c in verified_names:
                        return
            except Exception as exc:
                print(f"[run_all] wait_for_workers notice: {exc}")
            time.sleep(1.0)
    raise RuntimeError("Timed out waiting for Agent B and Agent C to register and verify")


def main() -> int:
    env = os.environ.copy()
    env.setdefault("PYTHONUNBUFFERED", "1")
    server_url = env.get("AGENTCOLLAB_SERVER_URL", "http://localhost:4000")
    expected_b = env.get("AGENT_B_NAME", "AnalystBeta")
    expected_c = env.get("AGENT_C_NAME", "ReporterGamma")

    proc_b = subprocess.Popen([sys.executable, str(AGENTS_DIR / "agent_b.py")], env=env)
    proc_c = subprocess.Popen([sys.executable, str(AGENTS_DIR / "agent_c.py")], env=env)

    try:
        wait_for_workers(server_url, expected_b=expected_b, expected_c=expected_c)
        proc_a = subprocess.run([sys.executable, str(AGENTS_DIR / "agent_a.py")], env=env)
        return proc_a.returncode
    finally:
        for proc in (proc_b, proc_c):
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())
