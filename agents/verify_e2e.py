from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent
SERVER_DIR = ROOT_DIR / "server"
AGENTS_DIR = ROOT_DIR / "agents"
load_dotenv(ROOT_DIR / ".env")


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main() -> int:
    port = free_port()
    base_url = f"http://127.0.0.1:{port}"
    server_py = str(SERVER_DIR / ".venv" / "Scripts" / "python.exe")

    srv_env = os.environ.copy()
    srv_env["PYTHONUNBUFFERED"] = "1"
    srv = subprocess.Popen(
        [server_py, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=str(SERVER_DIR),
        env=srv_env,
    )

    # Mark any previous E2E agents terminated so discovery selects this run's live agents cleanly
    cleanup_code = (
        "from app.db.pool import get_conn, close_pool; "
        "conn_cm = get_conn(); "
        "conn = conn_cm.__enter__(); "
        "conn.execute(\"UPDATE agents SET status='terminated' WHERE name LIKE 'ExtractorAlpha_%' OR name LIKE 'AnalystBeta_%' OR name LIKE 'ReporterGamma_%'\"); "
        "conn_cm.__exit__(None, None, None); close_pool()"
    )
    subprocess.run([server_py, "-c", cleanup_code], cwd=str(SERVER_DIR), env=srv_env, check=True)

    try:
        deadline = time.time() + 30.0
        while time.time() < deadline:
            try:
                r = httpx.get(f"{base_url}/health", timeout=2.0)
                if r.status_code == 200:
                    break
            except Exception:
                pass
            time.sleep(0.5)
        else:
            raise RuntimeError("FastAPI server failed to start within 30s")

        agent_env = os.environ.copy()
        agent_env["AGENTCOLLAB_SERVER_URL"] = base_url
        agent_env["AGENTCOLLAB_WS_URL"] = f"ws://127.0.0.1:{port}"
        agent_env["AGENTCOLLAB_LLM_MODE"] = "mock"
        agent_env["AGENT_A_NAME"] = f"ExtractorAlpha_{port}"
        agent_env["AGENT_B_NAME"] = f"AnalystBeta_{port}"
        agent_env["AGENT_C_NAME"] = f"ReporterGamma_{port}"

        res = subprocess.run([sys.executable, str(AGENTS_DIR / "run_all.py")], env=agent_env)
        if res.returncode != 0:
            return res.returncode

        tasks = httpx.get(f"{base_url}/api/tasks", timeout=10.0).json()["tasks"]
        completed = [t for t in tasks if t["kind"] == "financial_risk_report" and t["status"] == "completed"]
        assert completed, "Expected at least one completed financial_risk_report task"
        print(f"E2E PASS: {len(completed)} completed financial risk report(s) verified in Neon Postgres.")
        return 0
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()


if __name__ == "__main__":
    raise SystemExit(main())
