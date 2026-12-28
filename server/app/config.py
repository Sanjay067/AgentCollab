from __future__ import annotations

import os
from pathlib import Path
from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
load_dotenv(ROOT_DIR / ".env")
load_dotenv(ROOT_DIR / "server" / ".env", override=False)


class Settings:
    port: int = int(os.getenv("PORT", "4000"))
    database_url: str = os.getenv("DATABASE_URL", "").strip()
    test_database_url: str = os.getenv("TEST_DATABASE_URL", "").strip()
    operator_api_key: str = os.getenv("OPERATOR_API_KEY", "dev-operator-secret-change-me")
    replay_window_seconds: int = int(os.getenv("REPLAY_WINDOW_SECONDS", "60"))
    cors_origin: str = os.getenv("CORS_ORIGIN", "*")


settings = Settings()
