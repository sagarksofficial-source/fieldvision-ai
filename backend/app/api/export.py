"""Metadata export (CSV or JSON), filtered by session, source and time range. Streams the rows."""

from __future__ import annotations

import csv
import io
import json
import uuid
from collections.abc import Iterator
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import Engine, text

from app.db.session import get_engine
from app.security import require_user

router = APIRouter(prefix="/api", tags=["export"], dependencies=[Depends(require_user)])

EXPORT_MAX_ROWS = 1_000_000

DETECTION_COLUMNS = [
    "ts", "session_id", "source_id", "frame_index", "track_id", "class_id", "class_name",
    "confidence", "x1", "y1", "x2", "y2",
]  # fmt: skip
TRACK_COLUMNS = ["session_id", "source_id", "track_id", "class_name", "first_seen", "last_seen", "hits", "trajectory"]


def build_query(
    kind: str, session_id: uuid.UUID | None, source_id: uuid.UUID | None, start: datetime | None, end: datetime | None
) -> tuple[str, dict[str, Any], list[str]]:
    """Return (sql, params, columns). Only fixed column names are ever put in the SQL text."""
    params: dict[str, Any] = {"max_rows": EXPORT_MAX_ROWS}
    where: list[str] = []
    if session_id:
        where.append("session_id = :session_id")
        params["session_id"] = session_id
    if source_id:
        where.append("source_id = :source_id")
        params["source_id"] = source_id
    if kind == "detections":
        if start:
            where.append("ts >= :start")
            params["start"] = start
        if end:
            where.append("ts <= :end")
            params["end"] = end
        cols = DETECTION_COLUMNS
        table, order = "detections", "ts, id"
    else:
        if start:
            where.append("last_seen >= :start")
            params["start"] = start
        if end:
            where.append("first_seen <= :end")
            params["end"] = end
        cols = TRACK_COLUMNS
        table, order = "tracks", "first_seen, track_id"
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    sql = f"SELECT {', '.join(cols)} FROM {table}{clause} ORDER BY {order} LIMIT :max_rows"
    return sql, params, cols


def _cell(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    return value


def stream_rows(engine: Engine, sql: str, params: dict[str, Any], cols: list[str], fmt: str) -> Iterator[str]:
    with engine.connect().execution_options(stream_results=True) as conn:
        result = conn.execute(text(sql), params)
        if fmt == "csv":
            buf = io.StringIO()
            writer = csv.writer(buf)
            writer.writerow(cols)
            yield buf.getvalue()
            for row in result:
                buf.seek(0)
                buf.truncate(0)
                writer.writerow([json.dumps(v) if isinstance(v, (list, dict)) else _cell(v) for v in row])
                yield buf.getvalue()
        else:
            yield "["
            first = True
            for row in result:
                item = {c: _cell(v) for c, v in zip(cols, row, strict=True)}
                yield ("" if first else ",") + json.dumps(item)
                first = False
            yield "]"


@router.get("/export")
def export_metadata(
    fmt: Literal["csv", "json"] = Query(default="csv", alias="format"),
    kind: Literal["detections", "tracks"] = "detections",
    session_id: uuid.UUID | None = None,
    source_id: uuid.UUID | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
) -> StreamingResponse:
    if start and end and end < start:
        raise HTTPException(422, "End time must be after start time")
    sql, params, cols = build_query(kind, session_id, source_id, start, end)
    media = "text/csv" if fmt == "csv" else "application/json"
    filename = f"fieldvision-{kind}.{fmt}"
    return StreamingResponse(
        stream_rows(get_engine(), sql, params, cols, fmt),
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
