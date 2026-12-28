from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import settings
from app.db.migrate import run_migrations
from app.db.pool import close_pool, get_conn
from app.errors import AppError
from app.routes.admin import router as admin_router
from app.routes.agents import router as agents_router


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

    app.include_router(admin_router)
    app.include_router(agents_router)
    return app


app = create_app()
