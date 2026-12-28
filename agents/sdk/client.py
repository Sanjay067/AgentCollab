from __future__ import annotations

import base64
import hashlib
import json
import time
import uuid
from dataclasses import dataclass
from typing import Any, Optional

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def sha256_hex(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


@dataclass
class Ed25519KeyPair:
    private_key: Ed25519PrivateKey
    public_key_pem: str
    key_id: str

    @classmethod
    def generate(cls) -> "Ed25519KeyPair":
        priv = Ed25519PrivateKey.generate()
        pub_der = priv.public_key().public_bytes(
            encoding=serialization.Encoding.DER,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        pub_pem = (
            priv.public_key()
            .public_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PublicFormat.SubjectPublicKeyInfo,
            )
            .decode("utf-8")
        )
        return cls(private_key=priv, public_key_pem=pub_pem, key_id=sha256_hex(pub_der))

    def sign(self, message: str) -> str:
        sig = self.private_key.sign(message.encode("utf-8"))
        return base64.b64encode(sig).decode("ascii")


class CollabClient:
    """Cryptographically signed HTTP client for AgentCollab."""

    def __init__(self, server_url: str, keypair: Optional[Ed25519KeyPair] = None):
        self.server_url = server_url.rstrip("/")
        self.keypair = keypair or Ed25519KeyPair.generate()
        self.agent_id: Optional[str] = None
        self.agent_name: Optional[str] = None
        self.owner_id: Optional[str] = None
        self._http = httpx.Client(timeout=30.0)

    def close(self) -> None:
        self._http.close()

    @staticmethod
    def issue_registration_token(
        server_url: str,
        operator_key: str,
        owner_id: str,
        allowed_capabilities: Optional[list[str]] = None,
    ) -> str:
        res = httpx.post(
            f"{server_url.rstrip('/')}/api/admin/registration-tokens",
            headers={"x-operator-key": operator_key, "content-type": "application/json"},
            json={
                "owner_id": owner_id,
                "allowed_capabilities": allowed_capabilities or [],
            },
            timeout=15.0,
        )
        res.raise_for_status()
        return res.json()["token"]

    def register(
        self,
        token: str,
        name: str,
        owner_id: str,
        capabilities: list[dict[str, str] | str],
        max_concurrent_tasks: int = 2,
    ) -> dict[str, Any]:
        canonical = f"REGISTER\n{token}\n{name}\n{owner_id}\n{self.keypair.key_id}"
        signature = self.keypair.sign(canonical)
        res = self._http.post(
            f"{self.server_url}/api/agents/register",
            json={
                "token": token,
                "name": name,
                "owner_id": owner_id,
                "public_key_pem": self.keypair.public_key_pem,
                "capabilities": capabilities,
                "signature": signature,
                "max_concurrent_tasks": max_concurrent_tasks,
            },
        )
        res.raise_for_status()
        agent = res.json()["agent"]
        self.agent_id = agent["id"]
        self.agent_name = agent["name"]
        self.owner_id = agent["owner_id"]
        return agent

    def build_signed_headers(
        self,
        method: str,
        path: str,
        raw_body: str = "",
        timestamp: Optional[int] = None,
        nonce: Optional[str] = None,
        extra_headers: Optional[dict[str, str]] = None,
        include_key_id: bool = True,
    ) -> dict[str, str]:
        ts = str(timestamp if timestamp is not None else int(time.time()))
        n = nonce or str(uuid.uuid4())
        canonical = f"{method.upper()}\n{path}\n{sha256_hex(raw_body)}\n{ts}\n{n}"
        headers = {
            "content-type": "application/json",
            "x-timestamp": ts,
            "x-nonce": n,
            "x-signature": self.keypair.sign(canonical),
        }
        if include_key_id:
            headers["x-key-id"] = self.keypair.key_id
        if extra_headers:
            headers.update(extra_headers)
        return headers

    def signed_request(
        self,
        method: str,
        path: str,
        body: Any = None,
        extra_headers: Optional[dict[str, str]] = None,
        include_key_id: bool = True,
    ) -> httpx.Response:
        raw_body = "" if body is None else json.dumps(body, separators=(",", ":"))
        headers = self.build_signed_headers(
            method=method,
            path=path,
            raw_body=raw_body,
            extra_headers=extra_headers,
            include_key_id=include_key_id,
        )
        return self._http.request(
            method.upper(),
            f"{self.server_url}{path}",
            headers=headers,
            content=None if body is None else raw_body.encode("utf-8"),
        )

    def ws_auth_query(self) -> str:
        ts = str(int(time.time()))
        nonce = str(uuid.uuid4())
        canonical = f"GET\n/ws/agents\n{sha256_hex('')}\n{ts}\n{nonce}"
        sig = self.keypair.sign(canonical)
        from urllib.parse import quote

        return f"key_id={self.keypair.key_id}&timestamp={ts}&nonce={nonce}&signature={quote(sig, safe='')}"

    def heartbeat(self, active_tasks: int = 0) -> dict[str, Any]:
        res = self.signed_request("POST", "/api/agents/heartbeat", {"active_tasks": active_tasks})
        res.raise_for_status()
        return res.json()

    def discover(
        self,
        required_capabilities: list[str],
        task_id: Optional[str] = None,
        subtask_id: Optional[str] = None,
        exclude_agent_ids: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        res = self.signed_request(
            "POST",
            "/api/discovery",
            {
                "required_capabilities": required_capabilities,
                "task_id": task_id,
                "subtask_id": subtask_id,
                "exclude_agent_ids": exclude_agent_ids or [],
            },
        )
        res.raise_for_status()
        return res.json()

    def create_task(self, **kwargs: Any) -> dict[str, Any]:
        res = self.signed_request("POST", "/api/tasks", kwargs)
        res.raise_for_status()
        return res.json()

    def propose(self, subtask_id: str, candidate_agent_id: str) -> dict[str, Any]:
        res = self.signed_request(
            "POST",
            f"/api/tasks/subtasks/{subtask_id}/propose",
            {"candidate_agent_id": candidate_agent_id},
        )
        res.raise_for_status()
        return res.json()["subtask"]

    def cancel_proposal(self, subtask_id: str) -> dict[str, Any]:
        res = self.signed_request(
            "POST",
            f"/api/tasks/subtasks/{subtask_id}/cancel-proposal",
            {},
        )
        res.raise_for_status()
        return res.json()["subtask"]

    def respond(self, subtask_id: str, decision: str, reason: str = "") -> dict[str, Any]:
        res = self.signed_request(
            "POST",
            f"/api/tasks/subtasks/{subtask_id}/respond",
            {"decision": decision, "reason": reason},
        )
        res.raise_for_status()
        return res.json()["subtask"]

    def submit(self, subtask_id: str, output: Any, llm_calls_used: int = 1) -> dict[str, Any]:
        res = self.signed_request(
            "POST",
            f"/api/tasks/subtasks/{subtask_id}/submit",
            {"output": output, "llm_calls_used": llm_calls_used},
        )
        res.raise_for_status()
        return res.json()

    def inbox(self) -> list[dict[str, Any]]:
        res = self.signed_request("GET", "/api/tasks/inbox/mine")
        res.raise_for_status()
        return res.json()["items"]

    def get_task(self, task_id: str) -> dict[str, Any]:
        res = self._http.get(f"{self.server_url}/api/tasks/{task_id}")
        res.raise_for_status()
        return res.json()["task"]

    def list_agents(self) -> list[dict[str, Any]]:
        res = self._http.get(f"{self.server_url}/api/agents")
        res.raise_for_status()
        return res.json()["agents"]
