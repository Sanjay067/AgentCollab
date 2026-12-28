from __future__ import annotations

import json
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import settings
from app.db.migrate import run_migrations
from app.db.pool import close_pool, get_conn
from app.errors import AppError
from app.routes.admin import router as admin_router
from app.routes.agents import router as agents_router
from app.routes.discovery import router as discovery_router
from app.routes.tasks import router as tasks_router
from app.services.identity import build_request_canonical, verify_ed25519_signature
from app.ws.broadcaster import manager


@asynccontextmanager
async def lifespan(_app: FastAPI):
    run_migrations()
    yield
    close_pool()


def create_app() -> FastAPI:
    app = FastAPI(title="AgentCollab Server", version="0.1.0", lifespan=lifespan)

    origins = ["*"] if settings.cors_origin == "*" else [o.strip() for o in settings.cors_origin.split(",")]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(AppError)
    async def app_error_handler(_request: Request, exc: AppError):
        return JSONResponse(status_code=exc.status, content={"error": exc.message, "code": exc.code})

    @app.get("/health")
    def health():
        try:
            with get_conn() as conn:
                conn.execute("SELECT 1").fetchone()
            return {"status": "ok", "service": "agentcollab-server"}
        except Exception as exc:
            return JSONResponse(status_code=503, content={"status": "degraded", "error": str(exc)})

    @app.websocket("/ws/dashboard")
    async def ws_dashboard(ws: WebSocket):
        await manager.connect_dashboard(ws)
        try:
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            manager.disconnect_dashboard(ws)

    @app.websocket("/ws/agents")
    async def ws_agents(ws: WebSocket):
        key_id = ws.query_params.get("key_id")
        ts_raw = ws.query_params.get("timestamp")
        nonce = ws.query_params.get("nonce")
        signature = ws.query_params.get("signature")

        if not key_id or not ts_raw or not nonce or not signature:
            await ws.close(code=4401)
            return
        try:
            ts_int = int(ts_raw)
        except ValueError:
            await ws.close(code=4401)
            return
        if abs(int(time.time()) - ts_int) > settings.replay_window_seconds:
            await ws.close(code=4401)
            return

        def _auth_ws_agent():
            with get_conn() as conn:
                ag = conn.execute("SELECT * FROM agents WHERE key_id = %s", (key_id,)).fetchone()
                if not ag or ag["status"] != "active":
                    return None, 4403
                canonical = build_request_canonical(
                    method="GET",
                    path="/ws/agents",
                    raw_body=b"",
                    timestamp=ts_raw,
                    nonce=nonce,
                )
                if not verify_ed25519_signature(ag["public_key_pem"], canonical, signature):
                    return None, 4401
                with conn.transaction():
                    inserted = conn.execute(
                        """
                        INSERT INTO used_nonces (key_id, nonce, expires_at)
                        VALUES (%s, %s, NOW() + INTERVAL '5 minutes')
                        ON CONFLICT (key_id, nonce) DO NOTHING
                        RETURNING nonce
                        """,
                        (ag["key_id"], nonce),
                    ).fetchone()
                    if not inserted:
                        return None, 4401
                return dict(ag), 0

        agent, err_code = await run_in_threadpool(_auth_ws_agent)
        if not agent:
            await ws.close(code=err_code)
            return

        agent_id = str(agent["id"])
        await manager.connect_agent(agent_id, ws)
        try:
            while True:
                raw = await ws.receive_text()
                try:
                    msg = json.loads(raw)
                except Exception:
                    continue
                if isinstance(msg, dict) and msg.get("type") == "heartbeat":
                    active_tasks = max(0, int(msg.get("active_tasks") or 0))

                    def _save_ws_hb() -> None:
                        with get_conn() as conn:
                            with conn.transaction():
                                conn.execute(
                                    "UPDATE agents SET active_tasks = %s, last_heartbeat_at = NOW(), updated_at = NOW() WHERE id = %s",
                                    (active_tasks, agent_id),
                                )

                    await run_in_threadpool(_save_ws_hb)
                    await manager.broadcast("agent_heartbeat", {"agent_id": agent_id, "active_tasks": active_tasks})
        except WebSocketDisconnect:
            manager.disconnect_agent(agent_id, ws)

    app.include_router(admin_router)
    app.include_router(agents_router)
    app.include_router(discovery_router)
    app.include_router(tasks_router)
    return app


app = create_app()
