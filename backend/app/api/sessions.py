"""Sessions: start, stop, inspect. The API only records the request and puts a job in the queue."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_queue
from app.config import Settings, get_settings
from app.db.models import CaptureSession, Source, Track
from app.db.session import get_db
from app.schemas import SessionCreate, SessionOut, TrackOut
from app.security import require_user
from app.work_queue import WorkQueue

router = APIRouter(prefix="/api/sessions", tags=["sessions"], dependencies=[Depends(require_user)])


@router.post("", response_model=SessionOut, status_code=status.HTTP_201_CREATED)
def start_session(
    body: SessionCreate,
    db: Session = Depends(get_db),
    queue: WorkQueue = Depends(get_queue),
    settings: Settings = Depends(get_settings),
    current_user: object = Depends(require_user),
) -> CaptureSession:
    src = db.get(Source, body.source_id)
    if src is None:
        raise HTTPException(404, "Source not found")
    if src.kind == "rtsp" and not settings.rtsp_enabled:
        raise HTTPException(403, "RTSP is disabled")
    if src.kind == "local" and not settings.local_camera_enabled:
        raise HTTPException(403, "Local camera mode is disabled")
    if body.record_video and not settings.allow_recording:
        raise HTTPException(403, "Recording is switched off on this server (ALLOW_RECORDING=false)")
    if body.record_video and getattr(current_user, "role", None) != "admin":
        raise HTTPException(403, "Only administrators can start a recording")
    sess = CaptureSession(
        source_id=src.id,
        status="pending",
        model_name=settings.model_name,
        conf_threshold=body.conf_threshold if body.conf_threshold is not None else settings.conf_threshold,
        record_video=body.record_video,
    )
    db.add(sess)
    try:
        db.commit()  # the unique index allows only one live session per source
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "This source already has a running session. Stop it first.") from None
    queue.clear_session(str(sess.id))
    queue.enqueue_start(str(sess.id))
    return sess


@router.get("", response_model=list[SessionOut])
def list_sessions(
    source_id: uuid.UUID | None = None,
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=500),
    db: Session = Depends(get_db),
) -> list[CaptureSession]:
    stmt = select(CaptureSession).order_by(CaptureSession.created_at.desc()).limit(limit)
    if source_id:
        stmt = stmt.where(CaptureSession.source_id == source_id)
    if status_filter:
        stmt = stmt.where(CaptureSession.status == status_filter)
    return list(db.scalars(stmt))


@router.get("/{session_id}", response_model=SessionOut)
def get_session(session_id: uuid.UUID, db: Session = Depends(get_db)) -> CaptureSession:
    sess = db.get(CaptureSession, session_id)
    if sess is None:
        raise HTTPException(404, "Session not found")
    return sess


@router.post("/{session_id}/stop", response_model=SessionOut)
def stop_session(
    session_id: uuid.UUID, db: Session = Depends(get_db), queue: WorkQueue = Depends(get_queue)
) -> CaptureSession:
    sess = db.get(CaptureSession, session_id)
    if sess is None:
        raise HTTPException(404, "Session not found")
    if sess.status in ("stopped", "completed", "failed"):
        return sess
    queue.request_stop(str(session_id))
    if queue.owner(str(session_id)) is None:
        # Nobody is running it (still waiting in the queue): close it right away.
        db.execute(
            update(CaptureSession)
            .where(CaptureSession.id == session_id, CaptureSession.status.in_(("pending", "stopping")))
            .values(status="stopped", ended_at=None)
        )
        db.commit()
        queue.clear_session(str(session_id))
    else:
        db.execute(
            update(CaptureSession)
            .where(CaptureSession.id == session_id, CaptureSession.status == "running")
            .values(status="stopping")
        )
        db.commit()
    db.refresh(sess)
    return sess


@router.get("/{session_id}/tracks", response_model=list[TrackOut])
def session_tracks(
    session_id: uuid.UUID, limit: int = Query(default=200, ge=1, le=2000), db: Session = Depends(get_db)
) -> list[Track]:
    if db.get(CaptureSession, session_id) is None:
        raise HTTPException(404, "Session not found")
    return list(
        db.scalars(select(Track).where(Track.session_id == session_id).order_by(Track.last_seen.desc()).limit(limit))
    )


@router.get("/{session_id}/recording", response_class=FileResponse)
def session_recording(
    session_id: uuid.UUID,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> FileResponse:
    session = db.get(CaptureSession, session_id)
    if session is None:
        raise HTTPException(404, "Session not found")
    if not session.record_video:
        raise HTTPException(404, "This session did not record video")
    path = settings.resolve_dir(settings.recordings_dir) / f"{session_id}.mp4"
    if not path.is_file():
        raise HTTPException(404, "Recording is not available yet")
    return FileResponse(path, media_type="video/mp4", filename=f"fieldvision-{session_id}.mp4")
