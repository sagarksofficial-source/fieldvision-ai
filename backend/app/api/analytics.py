"""Analytics computed from stored detections, tracks, events, and live system measurements."""

from __future__ import annotations

import csv
import io
import json
import shutil
import subprocess
import uuid
from datetime import UTC, datetime, timedelta
from html import escape
from typing import Any, Literal

import psutil
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.audit import record_audit
from app.config import Settings, get_settings
from app.db.models import AnalyticsEvent, AuditLog, CaptureSession, Source, User, Zone
from app.db.session import get_db
from app.schemas import ZoneCreate
from app.security import require_admin, require_user

router = APIRouter(prefix="/api", tags=["analytics"])
VEHICLE_CLASSES = ("car", "truck", "bus", "motorcycle", "bicycle")
MAX_ANALYTIC_TRACKS = 10_000


def _range(start: datetime | None, end: datetime | None) -> tuple[datetime, datetime]:
    end_at = end or datetime.now(UTC)
    start_at = start or end_at - timedelta(days=7)
    if end_at < start_at:
        raise HTTPException(422, "End time must be after start time")
    return start_at, end_at


@router.get("/analytics/overview")
def overview(
    source_id: uuid.UUID | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    granularity: Literal["day", "week", "month"] = "day",
    db: Session = Depends(get_db),
    _: User = Depends(require_user),
) -> dict[str, Any]:
    start_at, end_at = _range(start, end)
    params = {"source_id": str(source_id) if source_id else None, "start": start_at, "end": end_at}
    summary = (
        db.execute(
            text(
                "SELECT count(*) AS total, avg(confidence) AS mean_confidence, min(confidence) AS min_confidence, "
                "max(confidence) AS max_confidence FROM detections "
                "WHERE ts >= :start AND ts <= :end AND (CAST(:source_id AS uuid) IS NULL OR source_id=:source_id)"
            ),
            params,
        )
        .mappings()
        .one()
    )
    class_rows = (
        db.execute(
            text(
                "SELECT class_name, count(*) AS count, avg(confidence) AS mean_confidence FROM detections "
                "WHERE ts >= :start AND ts <= :end AND (CAST(:source_id AS uuid) IS NULL OR source_id=:source_id) "
                "GROUP BY class_name ORDER BY count DESC"
            ),
            params,
        )
        .mappings()
        .all()
    )
    trend_rows = (
        db.execute(
            text(
                "SELECT date_trunc(:granularity, ts) AS bucket, class_name, count(*) AS count "
                "FROM detections WHERE ts >= :start AND ts <= :end "
                "AND (CAST(:source_id AS uuid) IS NULL OR source_id=:source_id) "
                "GROUP BY bucket, class_name ORDER BY bucket"
            ),
            {**params, "granularity": granularity},
        )
        .mappings()
        .all()
    )
    track_counts = (
        db.execute(
            text(
                "SELECT count(*) AS all_tracks, count(*) FILTER (WHERE s.status IN ('pending','running','stopping') "
                "AND t.last_seen >= now() - interval '15 seconds') AS active_tracks, "
                "count(*) FILTER (WHERE s.status IN ('pending','running','stopping') "
                "AND t.last_seen < now() - interval '15 seconds') AS stale_tracks "
                "FROM tracks t JOIN sessions s ON s.id=t.session_id "
                "WHERE t.last_seen >= :start AND t.last_seen <= :end "
                "AND (CAST(:source_id AS uuid) IS NULL OR t.source_id=:source_id)"
            ),
            params,
        )
        .mappings()
        .one()
    )
    event_rows = (
        db.execute(
            text(
                "SELECT kind, count(*) AS count FROM analytics_events "
                "WHERE occurred_at >= :start AND occurred_at <= :end "
                "AND (CAST(:source_id AS uuid) IS NULL OR source_id=:source_id) GROUP BY kind ORDER BY kind"
            ),
            params,
        )
        .mappings()
        .all()
    )
    vehicle_counts = {
        row["class_name"]: row["count"] for row in class_rows if row["class_name"].lower() in VEHICLE_CLASSES
    }
    person_rows = [row for row in class_rows if row["class_name"].lower() == "person"]
    return {
        "range": {"start": start_at, "end": end_at, "granularity": granularity},
        "detections": {
            "total": summary["total"],
            "mean_confidence": summary["mean_confidence"],
            "min_confidence": summary["min_confidence"],
            "max_confidence": summary["max_confidence"],
            "class_distribution": [dict(row) for row in class_rows],
            "trend": [
                {"bucket": row["bucket"], "class_name": row["class_name"], "count": row["count"]} for row in trend_rows
            ],
        },
        "tracking": {
            "tracks_observed": track_counts["all_tracks"],
            "active_tracks": track_counts["active_tracks"],
            "stale_tracks": track_counts["stale_tracks"],
            "stale_track_definition_seconds": 15,
            "accuracy": {
                "available": False,
                "reason": "Import a labeled ground-truth evaluation dataset to calculate tracking accuracy.",
            },
        },
        "events": {row["kind"]: row["count"] for row in event_rows},
        "people": {
            "detections": person_rows[0]["count"] if person_rows else None,
            "available": bool(person_rows),
            "reason": None if person_rows else "No detections with the model class 'person' in this date range.",
        },
        "vehicles": {
            "counts": vehicle_counts,
            "available": bool(vehicle_counts),
            "supported_class_names": list(VEHICLE_CLASSES),
        },
        "performance_metrics": {
            "available": False,
            "reason": "Precision, recall, mAP, F1, MOTA, IDF1, and HOTA require a labeled evaluation dataset.",
        },
        "cross_camera_reidentification": {
            "available": False,
            "reason": "Track IDs are local to each session; no cross-camera identity model is configured.",
        },
    }


@router.get("/analytics/cameras")
def camera_status(
    db: Session = Depends(get_db),
    _: User = Depends(require_user),
) -> list[dict[str, Any]]:
    sources = db.scalars(select(Source).order_by(Source.created_at.desc())).all()
    latest_rows = (
        db.execute(
            text(
                "SELECT DISTINCT ON (source_id) source_id, id AS session_id, status, started_at, ended_at, "
                "last_frame_at, "
                "frame_width, frame_height, frames_processed, error, model_name, created_at "
                "FROM sessions ORDER BY source_id, created_at DESC"
            )
        )
        .mappings()
        .all()
    )
    latest = {str(row["source_id"]): row for row in latest_rows}
    now = datetime.now(UTC)
    out = []
    for source in sources:
        session = latest.get(str(source.id))
        state = "never_started"
        uptime = None
        if session:
            status_value = session["status"]
            if status_value == "running":
                frame_at = session["last_frame_at"]
                if frame_at and (now - frame_at).total_seconds() <= 15:
                    state = "online"
                elif session["started_at"] and (now - session["started_at"]).total_seconds() <= 30:
                    state = "connecting"
                else:
                    state = "stalled"
            else:
                state = "failed" if status_value == "failed" else "offline"
            if session["started_at"]:
                stop = session["ended_at"] or now
                uptime = max(0, int((stop - session["started_at"]).total_seconds()))
        out.append(
            {
                "id": source.id,
                "name": source.name,
                "kind": source.kind,
                "location": source.location,
                "latitude": source.latitude,
                "longitude": source.longitude,
                "status": state,
                "session_status": session["status"] if session else None,
                "resolution": (
                    f"{session['frame_width']} × {session['frame_height']}"
                    if session and session["frame_width"] and session["frame_height"]
                    else None
                ),
                "uptime_seconds": uptime,
                "frames_processed": session["frames_processed"] if session else 0,
                "last_frame_at": session["last_frame_at"] if session else None,
                "error": session["error"] if session else None,
                "bitrate_bps": None,
                "bitrate_reason": "Stream bitrate is not instrumented for this source type.",
            }
        )
    return out


@router.get("/analytics/heatmap")
def heatmap(
    heatmap_type: Literal["occupancy", "movement", "crowd", "vehicle"] = "occupancy",
    source_id: uuid.UUID | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    db: Session = Depends(get_db),
    _: User = Depends(require_user),
) -> dict[str, Any]:
    start_at, end_at = _range(start, end)
    params: dict[str, Any] = {
        "source_id": str(source_id) if source_id else None,
        "start": start_at,
        "end": end_at,
    }
    cells: dict[tuple[int, int], int] = {}
    reason = None
    if heatmap_type == "movement":
        rows = db.execute(
            text(
                "SELECT trajectory FROM tracks WHERE last_seen >= :start AND first_seen <= :end "
                "AND (CAST(:source_id AS uuid) IS NULL OR source_id=:source_id) LIMIT :max_tracks"
            ),
            {**params, "max_tracks": MAX_ANALYTIC_TRACKS},
        ).scalars()
        for trajectory in rows:
            for point in trajectory:
                if len(point) < 3:
                    continue
                _, x, y = point
                cell = (min(9, max(0, int(float(x) * 10))), min(9, max(0, int(float(y) * 10))))
                cells[cell] = cells.get(cell, 0) + 1
        reason = "Movement cells count stored trajectory points; they are not calibrated distances."
    else:
        condition = ""
        if heatmap_type == "crowd":
            condition = "AND lower(class_name)='person'"
        elif heatmap_type == "vehicle":
            condition = "AND lower(class_name) IN ('car','truck','bus','motorcycle','bicycle')"
        rows = (
            db.execute(
                text(
                    "SELECT least(9,greatest(0,floor(((x1+x2)/2)*10)::int)) AS x, "
                    "least(9,greatest(0,floor(((y1+y2)/2)*10)::int)) AS y, count(*) AS count "
                    "FROM detections WHERE ts >= :start AND ts <= :end "
                    "AND (CAST(:source_id AS uuid) IS NULL OR source_id=:source_id) "
                    f"{condition} GROUP BY x,y"
                ),
                params,
            )
            .mappings()
            .all()
        )
        cells = {(row["x"], row["y"]): row["count"] for row in rows}
        if heatmap_type == "crowd":
            reason = "Only model detections labeled person are counted; this is not a calibrated crowd-size estimate."
        elif heatmap_type == "vehicle":
            reason = "Only detections with supported vehicle class names are counted."
    return {
        "type": heatmap_type,
        "range": {"start": start_at, "end": end_at},
        "grid_size": 10,
        "cells": [{"x": x, "y": y, "count": count} for (x, y), count in sorted(cells.items())],
        "total_observations": sum(cells.values()),
        "reason": reason,
    }


@router.get("/analytics/tracks")
def search_tracks(
    q: str | None = None,
    track_id: int | None = Query(default=None, ge=0),
    source_id: uuid.UUID | None = None,
    zone_id: uuid.UUID | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    limit: int = Query(default=100, ge=1, le=1000),
    db: Session = Depends(get_db),
    _: User = Depends(require_user),
) -> dict[str, Any]:
    start_at, end_at = _range(start, end)
    stmt = text(
        "SELECT t.session_id, t.source_id, s.name AS source_name, t.track_id, t.class_name, "
        "t.first_seen, t.last_seen, t.hits, t.trajectory, c.status AS session_status "
        "FROM tracks t JOIN sources s ON s.id=t.source_id JOIN sessions c ON c.id=t.session_id "
        "WHERE t.last_seen >= :start AND t.first_seen <= :end "
        "AND (CAST(:source_id AS uuid) IS NULL OR t.source_id=:source_id) "
        "AND (CAST(:track_id AS integer) IS NULL OR t.track_id=:track_id) "
        "AND (CAST(:q AS text) IS NULL OR t.class_name ILIKE :query OR CAST(t.track_id AS text)=:q) "
        "AND (CAST(:zone_id AS uuid) IS NULL OR EXISTS (SELECT 1 FROM analytics_events e "
        "WHERE e.session_id=t.session_id AND e.track_id=t.track_id AND e.zone_id=:zone_id)) "
        "ORDER BY t.last_seen DESC LIMIT :limit"
    )
    rows = (
        db.execute(
            stmt,
            {
                "start": start_at,
                "end": end_at,
                "source_id": str(source_id) if source_id else None,
                "track_id": track_id,
                "q": q,
                "query": f"%{q}%" if q else None,
                "zone_id": str(zone_id) if zone_id else None,
                "limit": limit,
            },
        )
        .mappings()
        .all()
    )
    tracks = []
    for row in rows:
        trajectory = row["trajectory"] or []
        speed = None
        direction = None
        if len(trajectory) >= 2:
            first, last = trajectory[0], trajectory[-1]
            elapsed = float(last[0]) - float(first[0])
            if elapsed > 0:
                dx, dy = float(last[1]) - float(first[1]), float(last[2]) - float(first[2])
                speed = ((dx * dx + dy * dy) ** 0.5) / elapsed
                direction = "right" if dx > 0.01 else "left" if dx < -0.01 else "down" if dy > 0.01 else "up"
        tracks.append(
            {
                "session_id": row["session_id"],
                "source_id": row["source_id"],
                "source_name": row["source_name"],
                "track_id": row["track_id"],
                "class_name": row["class_name"],
                "first_seen": row["first_seen"],
                "last_seen": row["last_seen"],
                "dwell_seconds": max(0, (row["last_seen"] - row["first_seen"]).total_seconds()),
                "hits": row["hits"],
                "trajectory": trajectory,
                "normalized_frame_units_per_second": speed,
                "physical_speed_available": False,
                "direction": direction,
                "session_status": row["session_status"],
            }
        )
    return {
        "tracks": tracks,
        "limit": limit,
        "physical_speed_reason": "Calibrate the camera to convert image-plane movement to physical speed.",
    }


@router.get("/analytics/routes")
def route_patterns(
    source_id: uuid.UUID | None = None,
    class_name: str | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    db: Session = Depends(get_db),
    _: User = Depends(require_user),
) -> dict[str, Any]:
    start_at, end_at = _range(start, end)
    rows = (
        db.execute(
            text(
                "SELECT trajectory, class_name FROM tracks WHERE first_seen >= :start AND last_seen <= :end "
                "AND (CAST(:source_id AS uuid) IS NULL OR source_id=:source_id) "
                "AND (CAST(:class_name AS text) IS NULL OR class_name=:class_name) LIMIT :max_tracks"
            ),
            {
                "start": start_at,
                "end": end_at,
                "source_id": str(source_id) if source_id else None,
                "class_name": class_name,
                "max_tracks": MAX_ANALYTIC_TRACKS,
            },
        )
        .mappings()
        .all()
    )
    routes: dict[tuple[int, int, int, int, str], int] = {}
    for row in rows:
        points = row["trajectory"] or []
        if len(points) < 2:
            continue
        first, last = points[0], points[-1]
        route = (
            min(9, max(0, int(float(first[1]) * 10))),
            min(9, max(0, int(float(first[2]) * 10))),
            min(9, max(0, int(float(last[1]) * 10))),
            min(9, max(0, int(float(last[2]) * 10))),
            row["class_name"],
        )
        routes[route] = routes.get(route, 0) + 1
    return {
        "routes": [
            {
                "origin_x": a,
                "origin_y": b,
                "destination_x": c,
                "destination_y": d,
                "class_name": name,
                "track_count": count,
            }
            for (a, b, c, d, name), count in sorted(routes.items(), key=lambda item: item[1], reverse=True)
        ],
        "coordinate_system": "normalized image coordinates, 10 × 10 grid",
        "physical_distance_available": False,
        "reason": (
            "Origin/destination cells use recorded image-space tracks; calibration is needed for physical "
            "locations and distances."
        ),
    }


@router.get("/analytics/detections")
def detection_log(
    source_id: uuid.UUID | None = None,
    session_id: uuid.UUID | None = None,
    class_name: str | None = Query(default=None, max_length=120),
    start: datetime | None = None,
    end: datetime | None = None,
    limit: int = Query(default=100, ge=1, le=1000),
    db: Session = Depends(get_db),
    _: User = Depends(require_user),
) -> list[dict[str, Any]]:
    start_at, end_at = _range(start, end)
    rows = (
        db.execute(
            text(
                "SELECT d.id, d.ts, d.source_id, s.name AS source_name, d.session_id, d.frame_index, "
                "d.track_id, d.class_name, d.confidence, d.x1, d.y1, d.x2, d.y2 "
                "FROM detections d JOIN sources s ON s.id=d.source_id "
                "WHERE d.ts >= :start AND d.ts <= :end "
                "AND (CAST(:source_id AS uuid) IS NULL OR d.source_id=:source_id) "
                "AND (CAST(:session_id AS uuid) IS NULL OR d.session_id=:session_id) "
                "AND (CAST(:class_name AS text) IS NULL OR d.class_name=:class_name) "
                "ORDER BY d.ts DESC,d.id DESC LIMIT :limit"
            ),
            {
                "start": start_at,
                "end": end_at,
                "source_id": str(source_id) if source_id else None,
                "session_id": str(session_id) if session_id else None,
                "class_name": class_name,
                "limit": limit,
            },
        )
        .mappings()
        .all()
    )
    return [dict(row) for row in rows]


@router.get("/analytics/events")
def event_log(
    source_id: uuid.UUID | None = None,
    kind: str | None = Query(default=None, max_length=64),
    start: datetime | None = None,
    end: datetime | None = None,
    limit: int = Query(default=200, ge=1, le=1000),
    db: Session = Depends(get_db),
    _: User = Depends(require_user),
) -> list[dict[str, Any]]:
    start_at, end_at = _range(start, end)
    stmt = (
        select(AnalyticsEvent, Source.name)
        .join(Source, Source.id == AnalyticsEvent.source_id)
        .where(
            AnalyticsEvent.occurred_at >= start_at,
            AnalyticsEvent.occurred_at <= end_at,
        )
    )
    if source_id:
        stmt = stmt.where(AnalyticsEvent.source_id == source_id)
    if kind:
        stmt = stmt.where(AnalyticsEvent.kind == kind)
    rows = db.execute(stmt.order_by(AnalyticsEvent.occurred_at.desc()).limit(limit)).all()
    return [
        {
            "id": event.id,
            "source_id": event.source_id,
            "source_name": source_name,
            "session_id": event.session_id,
            "zone_id": event.zone_id,
            "track_id": event.track_id,
            "kind": event.kind,
            "occurred_at": event.occurred_at,
            "details": event.details,
            "acknowledged": event.acknowledged_at is not None,
            "acknowledged_at": event.acknowledged_at,
        }
        for event, source_name in rows
    ]


@router.get("/analytics/alerts")
def alerts(
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
    _: User = Depends(require_user),
) -> list[dict[str, Any]]:
    failed = db.execute(
        select(CaptureSession, Source.name)
        .join(Source, Source.id == CaptureSession.source_id)
        .where(CaptureSession.status == "failed", CaptureSession.error.is_not(None))
        .order_by(CaptureSession.ended_at.desc())
        .limit(limit)
    ).all()
    event_rows = db.execute(
        select(AnalyticsEvent, Source.name)
        .join(Source, Source.id == AnalyticsEvent.source_id)
        .where(AnalyticsEvent.kind.in_(("intrusion", "loitering")))
        .order_by(AnalyticsEvent.occurred_at.desc())
        .limit(limit)
    ).all()
    combined = [
        {
            "id": f"session-{session.id}",
            "source_id": session.source_id,
            "source_name": source_name,
            "occurred_at": session.ended_at or session.created_at,
            "kind": "stream_failure",
            "message": session.error,
            "status": "unacknowledged",
            "response_seconds": None,
        }
        for session, source_name in failed
    ]
    combined.extend(
        {
            "id": f"event-{event.id}",
            "source_id": event.source_id,
            "source_name": source_name,
            "occurred_at": event.occurred_at,
            "kind": event.kind,
            "message": event.details.get("zone_name", event.kind),
            "status": "acknowledged" if event.acknowledged_at else "unacknowledged",
            "response_seconds": (event.acknowledged_at - event.occurred_at).total_seconds()
            if event.acknowledged_at
            else None,
        }
        for event, source_name in event_rows
    )
    return sorted(combined, key=lambda item: item["occurred_at"], reverse=True)[:limit]


@router.post("/analytics/events/{event_id}/acknowledge")
def acknowledge_event(
    event_id: int,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    event = db.get(AnalyticsEvent, event_id)
    if event is None:
        raise HTTPException(404, "Event not found")
    if event.acknowledged_at is None:
        event.acknowledged_at = datetime.now(UTC)
        event.acknowledged_by = user.id
        db.commit()
    return {"id": event.id, "acknowledged": True, "acknowledged_at": event.acknowledged_at}


@router.get("/analytics/zones")
def list_zones(
    source_id: uuid.UUID | None = None,
    db: Session = Depends(get_db),
    _: User = Depends(require_user),
) -> list[dict[str, Any]]:
    stmt = select(Zone).order_by(Zone.created_at.desc())
    if source_id:
        stmt = stmt.where(Zone.source_id == source_id)
    return [
        {
            "id": z.id,
            "source_id": z.source_id,
            "name": z.name,
            "shape": z.shape,
            "rule": z.rule,
            "points": z.points,
            "direction": z.direction,
            "dwell_seconds": z.dwell_seconds,
            "enabled": z.enabled,
        }
        for z in db.scalars(stmt)
    ]


@router.post("/analytics/zones", status_code=201)
def create_zone(
    body: ZoneCreate,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if db.get(Source, body.source_id) is None:
        raise HTTPException(404, "Source not found")
    zone = Zone(
        source_id=body.source_id,
        name=body.name.strip(),
        shape=body.shape,
        rule=body.rule,
        points=[list(point) for point in body.points],
        direction=body.direction,
        dwell_seconds=body.dwell_seconds,
        created_by=user.id,
    )
    db.add(zone)
    record_audit(db, user, "create", "zone", str(zone.id), {"source_id": str(body.source_id), "name": zone.name})
    db.commit()
    db.refresh(zone)
    return {
        "id": zone.id,
        "source_id": zone.source_id,
        "name": zone.name,
        "shape": zone.shape,
        "rule": zone.rule,
        "points": zone.points,
        "direction": zone.direction,
        "dwell_seconds": zone.dwell_seconds,
        "enabled": zone.enabled,
    }


@router.delete("/analytics/zones/{zone_id}", status_code=204)
def delete_zone(
    zone_id: uuid.UUID,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> None:
    zone = db.get(Zone, zone_id)
    if zone is None:
        raise HTTPException(404, "Zone not found")
    source_id = str(zone.source_id)
    db.delete(zone)
    record_audit(db, user, "delete", "zone", str(zone_id), {"source_id": source_id})
    db.commit()


@router.get("/analytics/system")
def system_metrics(
    settings: Settings = Depends(get_settings),
    _: User = Depends(require_user),
) -> dict[str, Any]:
    memory = psutil.virtual_memory()
    disk = psutil.disk_usage(str(settings.resolve_dir(".")))
    network = psutil.net_io_counters()
    gpu: dict[str, Any] = {
        "available": False,
        "utilization_percent": None,
        "memory_used_mb": None,
        "memory_total_mb": None,
        "reason": "No supported GPU telemetry was detected.",
    }
    command = shutil.which("nvidia-smi")
    if command:
        try:
            # Fixed nvidia-smi arguments and no user supplied command input.
            result = subprocess.run(  # noqa: S603
                [command, "--query-gpu=utilization.gpu,memory.used,memory.total", "--format=csv,noheader,nounits"],
                capture_output=True,
                check=True,
                text=True,
                timeout=1.5,
            )
            values = [float(value.strip()) for value in result.stdout.splitlines()[0].split(",")]
            gpu = {
                "available": True,
                "utilization_percent": values[0],
                "memory_used_mb": values[1],
                "memory_total_mb": values[2],
                "reason": None,
            }
        except (IndexError, ValueError, subprocess.SubprocessError):
            gpu["reason"] = "GPU telemetry command was present but did not return a valid measurement."
    return {
        "measured_at": datetime.now(UTC),
        "cpu": {"utilization_percent": psutil.cpu_percent(interval=0.1), "logical_cores": psutil.cpu_count()},
        "memory": {"utilization_percent": memory.percent, "used_bytes": memory.used, "total_bytes": memory.total},
        "disk": {"utilization_percent": disk.percent, "used_bytes": disk.used, "total_bytes": disk.total},
        "network": {
            "bytes_sent_total": network.bytes_sent,
            "bytes_received_total": network.bytes_recv,
            "rate_available": False,
            "reason": "Cumulative host network counters are available; per-camera bitrate is not instrumented.",
        },
        "gpu": gpu,
        "model": {"name": settings.model_name, "device_setting": settings.device, "image_size": settings.image_size},
        "drift": {"available": False, "reason": "No labeled baseline or drift evaluation is configured."},
    }


@router.get("/admin/audit")
def audit_log(
    limit: int = Query(default=200, ge=1, le=1000),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    rows = db.scalars(select(AuditLog).order_by(AuditLog.created_at.desc()).limit(limit)).all()
    return [
        {
            "id": row.id,
            "username": row.username,
            "action": row.action,
            "entity_type": row.entity_type,
            "entity_id": row.entity_id,
            "details": row.details,
            "created_at": row.created_at,
        }
        for row in rows
    ]


@router.get("/analytics/report")
def export_report(
    fmt: Literal["csv", "json", "xlsx", "pdf"] = Query(default="csv", alias="format"),
    source_id: uuid.UUID | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    db: Session = Depends(get_db),
    _: User = Depends(require_user),
) -> Response:
    start_at, end_at = _range(start, end)
    params = {"source_id": str(source_id) if source_id else None, "start": start_at, "end": end_at}
    aggregate = (
        db.execute(
            text(
                "SELECT count(*) AS detections, avg(confidence) AS confidence, count(DISTINCT class_name) AS classes "
                "FROM detections WHERE ts >= :start AND ts <= :end "
                "AND (CAST(:source_id AS uuid) IS NULL OR source_id=:source_id)"
            ),
            params,
        )
        .mappings()
        .one()
    )
    track_count = db.execute(
        text(
            "SELECT count(*) FROM tracks WHERE first_seen <= :end AND last_seen >= :start "
            "AND (CAST(:source_id AS uuid) IS NULL OR source_id=:source_id)"
        ),
        params,
    ).scalar_one()
    class_rows = (
        db.execute(
            text(
                "SELECT class_name, count(*) AS detections, avg(confidence) AS mean_confidence "
                "FROM detections WHERE ts >= :start AND ts <= :end "
                "AND (CAST(:source_id AS uuid) IS NULL OR source_id=:source_id) "
                "GROUP BY class_name ORDER BY detections DESC"
            ),
            params,
        )
        .mappings()
        .all()
    )
    event_rows = (
        db.execute(
            text(
                "SELECT kind, count(*) AS count FROM analytics_events "
                "WHERE occurred_at >= :start AND occurred_at <= :end "
                "AND (CAST(:source_id AS uuid) IS NULL OR source_id=:source_id) GROUP BY kind ORDER BY kind"
            ),
            params,
        )
        .mappings()
        .all()
    )
    report = {
        "title": "FieldVision AI analytics report",
        "generated_at": datetime.now(UTC).isoformat(),
        "range": {"start": start_at.isoformat(), "end": end_at.isoformat()},
        "metrics": {
            "detections": aggregate["detections"],
            "tracked_objects_observed": track_count,
            "mean_detection_confidence": aggregate["confidence"],
            "classes_observed": aggregate["classes"],
            "events": {row["kind"]: row["count"] for row in event_rows},
        },
        "classes": [dict(row) for row in class_rows],
        "limitations": [
            "Physical speed requires camera calibration.",
            "Precision, recall, mAP, F1, MOTA, IDF1, and HOTA require labeled ground-truth data.",
        ],
    }
    if fmt == "json":
        body, media = json.dumps(report, default=_json_default, indent=2), "application/json"
    elif fmt == "csv":
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(["group", "metric", "value", "mean_confidence"])
        for key, value in report["metrics"].items():
            writer.writerow(["summary", key, json.dumps(value) if isinstance(value, dict) else value, ""])
        for row in class_rows:
            writer.writerow(["class", row["class_name"], row["detections"], row["mean_confidence"]])
        body, media = buffer.getvalue(), "text/csv"
    elif fmt == "xlsx":
        data = [["group", "metric", "value", "mean_confidence"]]
        data.extend(
            [
                ["summary", key, json.dumps(value) if isinstance(value, dict) else value, ""]
                for key, value in report["metrics"].items()
            ]
        )
        data.extend([["class", row["class_name"], row["detections"], row["mean_confidence"]] for row in class_rows])
        body, media = _xlsx(data), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        lines = [
            report["title"],
            f"Generated: {report['generated_at']}",
            f"Range: {start_at.isoformat()} to {end_at.isoformat()}",
            f"Detections: {aggregate['detections']}",
            f"Tracked objects observed: {track_count}",
            f"Mean confidence: {aggregate['confidence'] if aggregate['confidence'] is not None else 'No detections'}",
            "Classes:",
        ]
        lines.extend(
            f"- {row['class_name']}: {row['detections']} detections, mean confidence {row['mean_confidence']:.3f}"
            for row in class_rows
        )
        lines.extend(
            [
                "",
                "Evaluation accuracy: unavailable without labeled ground-truth data.",
                "Physical speed: unavailable without camera calibration.",
            ]
        )
        body, media = _pdf(lines), "application/pdf"
    suffix = fmt
    return Response(
        body, media_type=media, headers={"Content-Disposition": f'attachment; filename="fieldvision-report.{suffix}"'}
    )


def _json_default(value: Any) -> str:
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _xlsx(rows: list[list[Any]]) -> bytes:
    from zipfile import ZIP_DEFLATED, ZipFile

    def cell_ref(row: int, column: int) -> str:
        return chr(64 + column) + str(row)

    xml_rows = []
    for row_number, row in enumerate(rows, start=1):
        cells = []
        for col_number, value in enumerate(row, start=1):
            ref = cell_ref(row_number, col_number)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                cells.append(f'<c r="{ref}"><v>{value}</v></c>')
            else:
                safe = escape(str(value if value is not None else ""))
                cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{safe}</t></is></c>')
        xml_rows.append(f'<row r="{row_number}">{"".join(cells)}</row>')
    sheet = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
        + "".join(xml_rows)
        + "</sheetData></worksheet>"
    )
    files = {
        "[Content_Types].xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.'
        'spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.'
        'spreadsheetml.worksheet+xml"/>'
        "</Types>",
        "_rels/.rels": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
        'officeDocument" Target="xl/workbook.xml"/>'
        "</Relationships>",
        "xl/workbook.xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="Analytics" sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
        'worksheet" Target="worksheets/sheet1.xml"/>'
        "</Relationships>",
        "xl/worksheets/sheet1.xml": sheet,
    }
    buffer = io.BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def _pdf(lines: list[str]) -> bytes:
    def pdf_text(value: str) -> str:
        safe = value.encode("latin-1", "replace").decode("latin-1")
        return safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    commands = ["BT", "/F1 11 Tf", "50 790 Td"]
    for index, line in enumerate(lines[:38]):
        if index:
            commands.append("0 -18 Td")
        commands.append(f"({pdf_text(line)[:150]}) Tj")
    commands.append("ET")
    stream = "\n".join(commands).encode("latin-1", "replace")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources "
        b"<< /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, body in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf.extend(f"{index} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = len(pdf)
    pdf.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        pdf.extend(f"{offset:010d} 00000 n \n".encode())
    pdf.extend(f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode())
    return bytes(pdf)
