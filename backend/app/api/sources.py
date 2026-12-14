"""Sources: browser camera, uploaded video files, RTSP/IP cameras, local OpenCV camera."""

from __future__ import annotations

import contextlib
import uuid
from pathlib import Path

import cv2
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_queue
from app.audit import record_audit
from app.config import Settings, get_settings
from app.db.models import CaptureSession, Source, User
from app.db.session import get_db
from app.schemas import SourceCreate, SourceOut, SourceSettingsUpdate, mask_uri
from app.security import require_admin, require_user
from app.work_queue import WorkQueue

router = APIRouter(prefix="/api/sources", tags=["sources"], dependencies=[Depends(require_user)])

ACTIVE = ("pending", "running", "stopping")
CHUNK = 1024 * 1024


def _to_out(src: Source, active: CaptureSession | None) -> SourceOut:
    return SourceOut(
        id=src.id,
        name=src.name,
        kind=src.kind,  # type: ignore[arg-type]
        uri=mask_uri(src.uri) if src.kind in ("rtsp", "local") else None,
        original_filename=src.original_filename,
        location=src.location,
        latitude=src.latitude,
        longitude=src.longitude,
        created_at=src.created_at,
        active_session_id=active.id if active else None,
        active_session_status=active.status if active else None,  # type: ignore[arg-type]
    )


def _active_sessions(db: Session) -> dict[uuid.UUID, CaptureSession]:
    rows = db.scalars(select(CaptureSession).where(CaptureSession.status.in_(ACTIVE))).all()
    return {r.source_id: r for r in rows}


@router.get("", response_model=list[SourceOut])
def list_sources(db: Session = Depends(get_db)) -> list[SourceOut]:
    active = _active_sessions(db)
    sources = db.scalars(select(Source).order_by(Source.created_at.desc())).all()
    return [_to_out(s, active.get(s.id)) for s in sources]


@router.post("", response_model=SourceOut, status_code=status.HTTP_201_CREATED)
def create_source(
    body: SourceCreate,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SourceOut:
    uri = (body.uri or "").strip() or None
    if body.kind == "rtsp":
        if not settings.rtsp_enabled:
            raise HTTPException(403, "RTSP is disabled. Set RTSP_ENABLED=true in .env to turn it on.")
        if not uri or not uri.lower().startswith(("rtsp://", "rtsps://")):
            raise HTTPException(422, "RTSP address must start with rtsp:// or rtsps://")
    elif body.kind == "local":
        if not settings.local_camera_enabled:
            raise HTTPException(403, "Local camera mode is disabled. Set LOCAL_CAMERA_ENABLED=true in .env.")
        uri = uri or "0"
        if not uri.isdigit() or int(uri) > 10:
            raise HTTPException(422, "Local camera address must be a device number such as 0")
    else:
        uri = None
    src = Source(name=body.name.strip(), kind=body.kind, uri=uri)
    db.add(src)
    db.flush()
    record_audit(db, admin, "create", "source", str(src.id), {"name": src.name, "kind": src.kind})
    db.commit()
    return _to_out(src, None)


@router.post("/upload", response_model=SourceOut, status_code=status.HTTP_201_CREATED)
async def upload_video(
    request: Request,
    admin: User = Depends(require_admin),
    file: UploadFile = File(...),
    name: str | None = Form(default=None),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SourceOut:
    original = Path(file.filename or "video").name
    ext = Path(original).suffix.lower()
    if ext not in settings.allowed_extensions:
        allowed = ", ".join(sorted(settings.allowed_extensions))
        raise HTTPException(415, f"File type {ext or '(none)'} not allowed. Allowed: {allowed}")
    limit = settings.max_upload_mb * 1024 * 1024
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit + 1_000_000:
        raise HTTPException(413, f"File is larger than {settings.max_upload_mb} MB")

    folder = settings.resolve_dir(settings.upload_dir)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{uuid.uuid4().hex}{ext}"  # random name: the user's file name is never used on disk
    written = 0
    try:
        with target.open("wb") as out:
            while chunk := await file.read(CHUNK):
                written += len(chunk)
                if written > limit:
                    raise HTTPException(413, f"File is larger than {settings.max_upload_mb} MB")
                out.write(chunk)
        cap = cv2.VideoCapture(str(target))
        try:
            readable = cap.isOpened() and cap.read()[0]
        finally:
            cap.release()
        if not readable:
            raise HTTPException(415, "This file could not be opened as a video")
    except BaseException:
        with contextlib.suppress(OSError):
            target.unlink(missing_ok=True)
        raise

    src = Source(
        name=(name or original).strip()[:120] or "Video file",
        kind="file",
        uri=str(target),
        original_filename=original[:200],
    )
    db.add(src)
    db.flush()
    record_audit(db, admin, "upload", "source", str(src.id), {"name": src.name, "kind": src.kind})
    db.commit()
    return _to_out(src, None)


@router.delete("/{source_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_source(
    source_id: uuid.UUID,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
    queue: WorkQueue = Depends(get_queue),
) -> None:
    src = db.get(Source, source_id)
    if src is None:
        raise HTTPException(404, "Source not found")
    for sess in db.scalars(
        select(CaptureSession).where(CaptureSession.source_id == source_id, CaptureSession.status.in_(ACTIVE))
    ):
        queue.request_stop(str(sess.id))
    path = Path(src.uri) if src.kind == "file" and src.uri else None
    record_audit(db, admin, "delete", "source", str(src.id), {"name": src.name, "kind": src.kind})
    db.delete(src)
    db.commit()
    if path:
        with contextlib.suppress(OSError):
            path.unlink(missing_ok=True)


@router.patch("/{source_id}/settings", response_model=SourceOut)
def update_source_settings(
    source_id: uuid.UUID,
    body: SourceSettingsUpdate,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> SourceOut:
    src = db.get(Source, source_id)
    if src is None:
        raise HTTPException(404, "Source not found")
    if "location" in body.model_fields_set:
        src.location = body.location.strip() if body.location else None
    if "latitude" in body.model_fields_set or "longitude" in body.model_fields_set:
        src.latitude, src.longitude = body.latitude, body.longitude
    record_audit(
        db,
        admin,
        "update",
        "source",
        str(src.id),
        {"name": src.name, "location": src.location, "latitude": src.latitude, "longitude": src.longitude},
    )
    db.commit()
    return _to_out(src, None)
