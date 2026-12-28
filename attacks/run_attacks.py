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
ATTACKS_DIR = ROOT_DIR / "attacks"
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

    try:
        deadline = time.time() + 30.0
        while time.time() < deadline:
            try:
                if httpx.get(f"{base_url}/health", timeout=2.0).status_code == 200:
                    break
            except Exception:
                pass
            time.sleep(0.5)
        else:
            raise RuntimeError("FastAPI server failed to start within 30s")

        atk_env = os.environ.copy()
        atk_env["AGENTCOLLAB_SERVER_URL"] = base_url
        atk_env["PYTHONUNBUFFERED"] = "1"

        scripts = [
            "attack_impersonation.py",
            "attack_fake_reviews.py",
            "attack_bad_work.py",
        ]
        for script in scripts:
            print(f"\n--- Running {script} ---")
            res = subprocess.run([sys.executable, str(ATTACKS_DIR / script)], env=atk_env)
            if res.returncode != 0:
                print(f"FAILED: {script} exited with {res.returncode}")
                return res.returncode

        print("\nALL 3 LIVE ATTACK SCRIPTS PASSED AGAINST SERVER.")
        return 0
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()


if __name__ == "__main__":
    raise SystemExit(main())
