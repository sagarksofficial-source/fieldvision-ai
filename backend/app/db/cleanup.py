"""Retention cleanup.  python -m app.db.cleanup --days 30"""

from __future__ import annotations

import argparse
import sys

from sqlalchemy import Engine, text

from app.db.session import get_engine


def cleanup(engine: Engine, days: int) -> dict[str, int]:
    with engine.begin() as conn:
        row = conn.execute(text("SELECT * FROM fv_cleanup(:d)"), {"d": days}).one()
    return {"detections_deleted": row[0], "tracks_deleted": row[1], "sessions_deleted": row[2]}


def main() -> int:
    parser = argparse.ArgumentParser(description="Delete metadata older than N days")
    parser.add_argument("--days", type=int, required=True)
    args = parser.parse_args()
    print(cleanup(get_engine(), args.days))
    return 0


if __name__ == "__main__":
    sys.exit(main())
