"""Health, public settings, WebSocket tickets, worker status, cleanup, robots.txt and sitemap.xml."""

from __future__ import annotations

from html import escape
from typing import Any

import redis
from fastapi import APIRouter, Depends, Query
from fastapi.responses import PlainTextResponse, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.deps import get_queue, get_redis
from app.config import Settings, get_settings
from app.db.cleanup import cleanup
from app.db.session import get_db, get_engine
from app.security import issue_ticket, require_admin, require_user
from app.seo import canonical_site_url
from app.work_queue import WorkQueue

router = APIRouter()

VERSION = "1.0.0"


@router.get("/api/health", tags=["system"])
def health(db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    """Public on purpose (no token): the web page needs it to know whether a login is required."""
    db_ok = redis_ok = True
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        db_ok = False
    try:
        get_redis().ping()
    except redis.RedisError:
        redis_ok = False
    return {
        "status": "ok" if db_ok and redis_ok else "degraded",
        "database": db_ok,
        "redis": redis_ok,
        "auth_required": True,
        "version": VERSION,
    }


@router.get("/api/config", tags=["system"], dependencies=[Depends(require_user)])
def public_config(settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    return {
        "model_name": settings.model_name,
        "conf_threshold": settings.conf_threshold,
        "rtsp_enabled": settings.rtsp_enabled,
        "local_camera_enabled": settings.local_camera_enabled,
        "allow_recording": settings.allow_recording,
        "max_upload_mb": settings.max_upload_mb,
        "allowed_extensions": sorted(settings.allowed_extensions),
        "max_frame_bytes": settings.max_frame_bytes,
        "retention_days": settings.retention_days,
    }


@router.post("/api/auth/ws-ticket", tags=["system"])
def ws_ticket(_: object = Depends(require_user)) -> dict[str, Any]:
    from app.security import TICKET_TTL_SECONDS

    return {"ticket": issue_ticket(get_redis()), "expires_in": TICKET_TTL_SECONDS}


@router.get("/api/workers", tags=["system"], dependencies=[Depends(require_user)])
def workers(queue: WorkQueue = Depends(get_queue)) -> list[dict[str, Any]]:
    return queue.workers()


@router.post("/api/maintenance/cleanup", tags=["system"], dependencies=[Depends(require_admin)])
def run_cleanup(days: int = Query(ge=1, le=3650)) -> dict[str, int]:
    return cleanup(get_engine(), days)


@router.get("/robots.txt", include_in_schema=False)
def robots(settings: Settings = Depends(get_settings)) -> PlainTextResponse:
    lines = ["User-agent: *", "Allow: /", "Disallow: /api/", "Disallow: /ws/"]
    base = canonical_site_url(settings.public_base_url)
    if base:
        lines.append(f"Sitemap: {base}sitemap.xml")
    return PlainTextResponse("\n".join(lines) + "\n")


@router.get("/sitemap.xml", include_in_schema=False)
def sitemap(settings: Settings = Depends(get_settings)) -> Response:
    base = canonical_site_url(settings.public_base_url)
    if not base:
        return PlainTextResponse("Set PUBLIC_BASE_URL to an HTTPS domain to publish a sitemap.\n", status_code=404)
    location = escape(base, quote=True)
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"  <url><loc>{location}</loc></url>\n"
        "</urlset>\n"
    )
    return Response(xml, media_type="application/xml")
