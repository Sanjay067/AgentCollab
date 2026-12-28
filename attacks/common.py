from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent
AGENTS_DIR = ROOT_DIR / "agents"
sys.path.insert(0, str(AGENTS_DIR))
load_dotenv(ROOT_DIR / ".env")

from sdk.client import CollabClient


def server_url() -> str:
    return os.getenv("AGENTCOLLAB_SERVER_URL", "http://localhost:4000")


def operator_key() -> str:
    return os.getenv("OPERATOR_API_KEY", "dev-operator-secret-change-me")


def register_agent(name: str, owner_id: str, capabilities: list[str]) -> tuple[CollabClient, dict]:
    client = CollabClient(server_url())
    token = CollabClient.issue_registration_token(server_url(), operator_key(), owner_id)
    agent = client.register(token=token, name=name, owner_id=owner_id, capabilities=capabilities)
    return client, agent


def fetch_agent(agent_id: str) -> dict:
    agents = CollabClient(server_url()).list_agents()
    return next(a for a in agents if a["id"] == agent_id)


def unique_suffix() -> str:
    return uuid.uuid4().hex[:6]
