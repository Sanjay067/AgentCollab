from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from fastapi import WebSocket


class ConnectionManager:
    """Manages real-time WebSocket streams for the dashboard and authenticated agents."""

    def __init__(self) -> None:
        self.dashboard_clients: set[WebSocket] = set()
        self.agent_clients: dict[str, set[WebSocket]] = {}

    async def connect_dashboard(self, ws: WebSocket) -> None:
        await ws.accept()
        self.dashboard_clients.add(ws)
        await ws.send_text(json.dumps({"event": "connected", "payload": {"channel": "dashboard"}}))

    def disconnect_dashboard(self, ws: WebSocket) -> None:
        self.dashboard_clients.discard(ws)

    async def connect_agent(self, agent_id: str, ws: WebSocket) -> None:
        await ws.accept()
        self.agent_clients.setdefault(agent_id, set()).add(ws)
        await ws.send_text(json.dumps({"event": "connected", "payload": {"agent_id": agent_id}}))

    def disconnect_agent(self, agent_id: str, ws: WebSocket) -> None:
        sockets = self.agent_clients.get(agent_id)
        if sockets:
            sockets.discard(ws)
            if not sockets:
                self.agent_clients.pop(agent_id, None)

    async def broadcast(self, event: str, payload: Any = None) -> None:
        msg = json.dumps(
            {
                "event": event,
                "payload": payload or {},
                "timestamp": datetime.now(timezone.utc).isoformat(),
            },
            default=str,
        )
        dead: list[WebSocket] = []
        for ws in list(self.dashboard_clients):
            try:
                await ws.send_text(msg)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.dashboard_clients.discard(ws)

    async def send_to_agent(self, agent_id: str, event: str, payload: Any = None) -> None:
        sockets = self.agent_clients.get(str(agent_id))
        if not sockets:
            return
        msg = json.dumps(
            {
                "event": event,
                "payload": payload or {},
                "timestamp": datetime.now(timezone.utc).isoformat(),
            },
            default=str,
        )
        dead: list[WebSocket] = []
        for ws in list(sockets):
            try:
                await ws.send_text(msg)
            except Exception:
                dead.append(ws)
        for ws in dead:
            sockets.discard(ws)


manager = ConnectionManager()
