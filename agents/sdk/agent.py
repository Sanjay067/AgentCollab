from __future__ import annotations

import inspect
import time
from typing import Any, Callable, Optional

from sdk.client import CollabClient
from sdk.llm import GeminiLLM


def capability(name: str, description: str = ""):
    """Decorator registering an agent capability handler on a CollabAgent subclass."""

    def decorator(fn: Callable[..., Any]):
        fn._collab_capability = {"name": name, "description": description}
        return fn

    return decorator


class CollabAgent:
    """
    Base class for AgentCollab agents.
    Handles Ed25519 registration, platform capability verification, heartbeat reporting,
    inbox polling/execution, and discovery/failover proposals.
    """

    def __init__(
        self,
        *,
        name: str,
        owner_id: str,
        server_url: str,
        operator_key: str,
        max_concurrent_tasks: int = 2,
    ):
        self.name = name
        self.owner_id = owner_id
        self.server_url = server_url.rstrip("/")
        self.operator_key = operator_key
        self.max_concurrent_tasks = max_concurrent_tasks
        self.client = CollabClient(server_url)
        self.llm = GeminiLLM()
        self.active_tasks = 0
        self._last_heartbeat_at = 0.0
        self._handlers: dict[str, Callable[..., Any]] = {}
        self._cap_specs: list[dict[str, str]] = []

        for _, member in inspect.getmembers(self, predicate=callable):
            meta = getattr(member, "_collab_capability", None)
            if meta:
                self._handlers[meta["name"]] = member
                self._cap_specs.append(meta)

    def register_and_verify(self, verify_platform_tasks: bool = True) -> dict[str, Any]:
        token = CollabClient.issue_registration_token(
            self.server_url,
            self.operator_key,
            self.owner_id,
        )
        agent = self.client.register(
            token=token,
            name=self.name,
            owner_id=self.owner_id,
            capabilities=self._cap_specs,
            max_concurrent_tasks=self.max_concurrent_tasks,
        )
        print(f"[{self.name}] Registered (id={agent['id']}, owner={self.owner_id}, R={agent['reputation']})")

        if verify_platform_tasks:
            for spec in self._cap_specs:
                cap_name = spec["name"]
                task_res = self.client.create_task(kind="platform_test", capability=cap_name)
                subtask = task_res["subtasks"][0]
                payload = task_res["task"]["input_payload"]
                output, llm_calls = self._handlers[cap_name](
                    {
                        "task_id": task_res["task"]["id"],
                        "subtask": subtask,
                        "input_payload": payload,
                        "upstream_outputs": {
                            "step_1": payload.get("upstream_figures"),
                            "step_2": payload.get("upstream_analysis"),
                        },
                        "feedback": None,
                    }
                )
                sub_res = self.client.submit(subtask["id"], output, llm_calls_used=llm_calls)
                print(
                    f"[{self.name}] Platform test '{cap_name}' -> {sub_res['status']} "
                    f"(R={sub_res['reputation_event']['score_after']})"
                )
        return agent

    def discover_and_assign(
        self,
        *,
        task_id: str,
        subtask_id: str,
        required_capabilities: list[str],
        exclude_agent_ids: Optional[list[str]] = None,
        wait_timeout_sec: float = 15.0,
    ) -> dict[str, Any]:
        excluded = list(exclude_agent_ids or [])
        discovery = self.client.discover(
            required_capabilities=required_capabilities,
            task_id=task_id,
            subtask_id=subtask_id,
            exclude_agent_ids=excluded,
        )
        ranked = discovery["ranked"]
        if not ranked:
            raise RuntimeError(f"No eligible candidates for {required_capabilities}")

        for cand in ranked:
            cand_id = cand["agent_id"]
            print(f"[{self.name}] Proposing {required_capabilities} to {cand['name']} (score={cand['score']})")
            self.client.propose(subtask_id, cand_id)

            deadline = time.time() + wait_timeout_sec
            accepted_or_rejected = False
            while time.time() < deadline:
                task = self.client.get_task(task_id)
                sub = next(s for s in task["subtasks"] if s["id"] == subtask_id)
                if sub["status"] == "accepted":
                    print(f"[{self.name}] {cand['name']} accepted subtask {subtask_id}")
                    return sub
                if sub["status"] == "pending":
                    print(f"[{self.name}] {cand['name']} rejected proposal; failing over to next candidate")
                    accepted_or_rejected = True
                    break
                time.sleep(0.5)

            if not accepted_or_rejected:
                print(f"[{self.name}] {cand['name']} timed out; withdrawing proposal and trying next candidate")
                self.client.cancel_proposal(subtask_id)

        raise RuntimeError(f"All {len(ranked)} candidate(s) rejected or timed out for {subtask_id}")

    def poll_once(self) -> int:
        """Processes pending proposals and ready subtasks in the agent's inbox."""
        now = time.time()
        if now - self._last_heartbeat_at >= 5.0:
            self.client.heartbeat(self.active_tasks)
            self._last_heartbeat_at = now
        items = self.client.inbox()
        processed = 0

        for item in items:
            sub_id = item["id"]
            cap = item["capability_required"]
            status = item["status"]

            if status == "proposed":
                if self.active_tasks >= self.max_concurrent_tasks or cap not in self._handlers:
                    self.client.respond(sub_id, "reject", "At capacity or unsupported capability")
                else:
                    self.client.respond(sub_id, "accept", "Ready to execute")
                    self.active_tasks += 1
                    processed += 1
                continue

            if status in ("accepted", "retry_requested") and item.get("upstream_ready", True):
                handler = self._handlers.get(cap)
                if not handler:
                    continue
                output, llm_calls = handler(
                    {
                        "task_id": item["task_id"],
                        "subtask": item,
                        "input_payload": item["input_payload"],
                        "upstream_outputs": item.get("upstream_outputs", {}),
                        "feedback": item.get("validation_feedback"),
                    }
                )
                result = self.client.submit(sub_id, output, llm_calls_used=llm_calls)
                print(f"[{self.name}] Submitted {cap} -> {result['status']}")
                if result["status"] in ("validated", "failed"):
                    self.active_tasks = max(0, self.active_tasks - 1)
                processed += 1

        return processed
