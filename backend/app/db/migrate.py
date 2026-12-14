"""Tiny SQL migration runner.

python -m app.db.migrate            # apply every new migrations/*.sql file
python -m app.db.migrate --status   # show what is applied
"""

from __future__ import annotations

import argparse
import sys

from sqlalchemy import text

from app.config import BACKEND_DIR
from app.db.session import get_engine

MIGRATIONS_DIR = BACKEND_DIR / "migrations"
LOCK_KEY = 727_001  # arbitrary number: stops two runners migrating at once


def run_migrations() -> list[str]:
    """Apply pending migrations in file-name order. Returns the names applied now."""
    applied_now: list[str] = []
    engine = get_engine()
    with engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": LOCK_KEY})
        conn.execute(
            text(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                "name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
            )
        )
        done = {r[0] for r in conn.execute(text("SELECT name FROM schema_migrations"))}
        for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
            if path.name in done:
                continue
            # exec_driver_sql lets psycopg run a file containing several statements.
            conn.exec_driver_sql(path.read_text(encoding="utf-8"))
            conn.execute(text("INSERT INTO schema_migrations (name) VALUES (:n)"), {"n": path.name})
            applied_now.append(path.name)
    return applied_now


def main() -> int:
    parser = argparse.ArgumentParser(description="Apply SQL migrations")
    parser.add_argument("--status", action="store_true", help="only list applied migrations")
    args = parser.parse_args()
    if args.status:
        with get_engine().connect() as conn:
            rows = conn.execute(text("SELECT name, applied_at FROM schema_migrations ORDER BY name")).all()
        for name, when in rows:
            print(f"{name}  applied {when:%Y-%m-%d %H:%M:%S}")
        return 0
    applied = run_migrations()
    print("Applied: " + ", ".join(applied) if applied else "Nothing to apply. Database is up to date.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
