from __future__ import annotations

from pathlib import Path
from app.db.pool import get_conn

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"


def run_migrations() -> None:
    files = sorted(p for p in MIGRATIONS_DIR.glob("*.sql"))
    with get_conn() as conn:
        with conn.transaction():
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                  version TEXT PRIMARY KEY,
                  applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
                """
            )
        for path in files:
            with conn.transaction():
                row = conn.execute(
                    "SELECT 1 FROM schema_migrations WHERE version = %s",
                    (path.name,),
                ).fetchone()
                if row:
                    continue
                sql = path.read_text(encoding="utf-8")
                conn.execute(sql)
                conn.execute(
                    "INSERT INTO schema_migrations (version) VALUES (%s) ON CONFLICT DO NOTHING",
                    (path.name,),
                )


if __name__ == "__main__":
    run_migrations()
    print("Migrations applied successfully.")
