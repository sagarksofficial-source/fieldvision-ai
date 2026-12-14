"""SessionRunner: reads frames of one session, runs detection + tracking, stores metadata, publishes live results."""

from __future__ import annotations

import base64
import json
import logging
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from sqlalchemy import Engine, insert, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import AnalyticsEvent, CaptureSession, Detection, Source, Track, Zone
from app.work_queue import WorkQueue
from app.workers.readers import BaseReader, EndOfStream, FileReader, Frame, LiveCaptureReader, RedisFrameReader
from app.workers.tracking import DetectorLike, HistoryBook, TrackedObject, Tracker
from app.workers.zones import ZoneMonitor

log = logging.getLogger("fieldvision.runner")

TrackerFactory = Callable[[], Any]


class Recorder:
    """Optional, opt-in: saves the annotated video. Off by default (see ALLOW_RECORDING)."""

    def __init__(self, path: Path, fps: float) -> None:
        self.path = path
        self.fps = fps
        self.writer: cv2.VideoWriter | None = None

    def write(self, image: np.ndarray, objects: list[TrackedObject]) -> None:
        h, w = image.shape[:2]
        if self.writer is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.writer = cv2.VideoWriter(str(self.path), cv2.VideoWriter.fourcc(*"mp4v"), self.fps, (w, h))
        canvas = image.copy()
        for o in objects:
            p1, p2 = (int(o.box[0] * w), int(o.box[1] * h)), (int(o.box[2] * w), int(o.box[3] * h))
            cv2.rectangle(canvas, p1, p2, (219, 100, 37), 2)
            cv2.putText(canvas, f"#{o.track_id} {o.class_name}", (p1[0], max(12, p1[1] - 4)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, (219, 100, 37), 1)  # fmt: skip
        self.writer.write(canvas)

    def close(self) -> None:
        if self.writer is not None:
            self.writer.release()


class MetadataWriter:
    """Collects rows and writes them to PostgreSQL in small batches (a commit per frame would be slow)."""

    def __init__(self, engine: Engine, session_id: str, source_id: str, flush_seconds: float) -> None:
        self.engine = engine
        self.session_id = session_id
        self.source_id = source_id
        self.session_uuid = uuid.UUID(session_id)
        self.source_uuid = uuid.UUID(source_id)
        self.flush_seconds = flush_seconds
        self.rows: list[dict[str, Any]] = []
        self.event_rows: list[dict[str, Any]] = []
        self.history = HistoryBook(source_id)
        self.frames = 0
        self._last_flush = time.monotonic()

    def add(self, ts: float, frame_index: int, objects: list[TrackedObject]) -> None:
        when = datetime.fromtimestamp(ts, UTC)
        self.frames += 1
        for o in objects:
            self.rows.append(
                {
                    "session_id": self.session_uuid,
                    "source_id": self.source_uuid,
                    "frame_index": frame_index,
                    "ts": when,
                    "track_id": o.track_id,
                    "class_id": o.class_id,
                    "class_name": o.class_name,
                    "confidence": min(max(o.confidence, 0.0), 1.0),
                    "x1": o.box[0],
                    "y1": o.box[1],
                    "x2": o.box[2],
                    "y2": o.box[3],
                }
            )
        self.history.update(ts, objects)

    def due(self) -> bool:
        return time.monotonic() - self._last_flush >= self.flush_seconds

    def flush(self) -> None:
        self._last_flush = time.monotonic()
        track_rows = self.history.dirty_rows(self.session_id)
        for r in track_rows:
            r["session_id"], r["source_id"] = self.session_uuid, self.source_uuid
        if not self.rows and not track_rows and not self.frames:
            return
        rows, self.rows = self.rows, []
        event_rows, self.event_rows = self.event_rows, []
        try:
            with self.engine.begin() as conn:
                if rows:
                    conn.execute(insert(Detection), rows)
                if track_rows:
                    stmt = pg_insert(Track)
                    stmt = stmt.on_conflict_do_update(
                        index_elements=["session_id", "track_id"],
                        set_={
                            "class_name": stmt.excluded.class_name,
                            "last_seen": stmt.excluded.last_seen,
                            "hits": stmt.excluded.hits,
                            "trajectory": stmt.excluded.trajectory,
                        },
                    )
                    conn.execute(stmt, track_rows)
                if event_rows:
                    conn.execute(insert(AnalyticsEvent), event_rows)
                conn.execute(
                    update(CaptureSession)
                    .where(CaptureSession.id == self.session_uuid)
                    .values(frames_processed=self.frames, last_frame_at=datetime.now(UTC))
                )
        except Exception:
            self.rows = rows + self.rows  # keep the rows and try again at the next flush
            self.event_rows = event_rows + self.event_rows
            raise

    def add_events(self, events: list[dict[str, Any]]) -> None:
        for event in events:
            self.event_rows.append(
                {
                    "source_id": self.source_uuid,
                    "session_id": self.session_uuid,
                    **event,
                }
            )


class SessionRunner:
    """All state of one live feed. Runs inside a worker process; never shared between feeds."""

    def __init__(
        self,
        session_id: str,
        settings: Settings,
        engine: Engine,
        queue: WorkQueue,
        detector: DetectorLike,
        worker_id: str,
        tracker_factory: TrackerFactory | None = None,
    ) -> None:
        self.session_id = session_id
        self.settings = settings
        self.engine = engine
        self.queue = queue
        self.detector = detector
        self.worker_id = worker_id
        self.done = False
        self.final_status = "running"

        with Session(engine) as db:
            sess = db.get(CaptureSession, _uuid(session_id))
            if sess is None or sess.status not in ("pending", "running", "stopping"):
                raise LookupError("session is not startable")
            src = db.get(Source, sess.source_id)
            if src is None:
                raise LookupError("source missing")
            self.source_id = str(src.id)
            self.kind = src.kind
            self.uri = src.uri
            self.conf = float(sess.conf_threshold)
            self.record = bool(sess.record_video) and settings.allow_recording
            configured_zones = [
                {
                    "id": str(zone.id),
                    "name": zone.name,
                    "shape": zone.shape,
                    "rule": zone.rule,
                    "points": zone.points,
                    "direction": zone.direction,
                    "dwell_seconds": zone.dwell_seconds,
                }
                for zone in db.scalars(select(Zone).where(Zone.source_id == src.id, Zone.enabled)).all()
            ]

        self.reader: BaseReader = self._make_reader()
        make = tracker_factory or (
            lambda: Tracker(
                settings.tracker_embedder,
                settings.tracker_max_age,
                settings.tracker_n_init,
                use_gpu=getattr(detector, "device", "cpu") == "cuda",
            )  # fmt: skip
        )
        self.tracker = make()  # new tracker per session = isolated state
        self.writer = MetadataWriter(engine, session_id, self.source_id, settings.db_flush_seconds)
        self.zone_monitor = ZoneMonitor(configured_zones)
        self.recorder: Recorder | None = None
        self._set_status("running", started=True)

        self._fps = 0.0
        self._last_done: float | None = None
        self._infer_ms = 0.0
        self._errors = 0
        self._size: tuple[int, int] | None = None
        self._next_house = 0.0
        self._last_reader_state = "ok"
        self._frames_total = 0
        self._publish_status("running")

    # ---- setup ------------------------------------------------------
    def _make_reader(self) -> BaseReader:
        s = self.settings
        if self.kind == "browser":
            return RedisFrameReader(self.queue, self.session_id)
        if self.kind == "file":
            return FileReader(self.uri or "", realtime=s.file_playback.lower() != "asfast")
        return LiveCaptureReader(self.uri or "0", s.reconnect_give_up_seconds)

    def _set_status(self, status: str, started: bool = False, error: str | None = None, ended: bool = False) -> None:
        values: dict[str, Any] = {"status": status, "worker_id": self.worker_id}
        if started:
            values["started_at"] = datetime.now(UTC)
            values["error"] = None
        if ended:
            values["ended_at"] = datetime.now(UTC)
        if error is not None:
            values["error"] = error[:500]
        with self.engine.begin() as conn:
            conn.execute(update(CaptureSession).where(CaptureSession.id == _uuid(self.session_id)).values(**values))

    def _publish_status(self, state: str, error: str | None = None) -> None:
        self.queue.publish(self.session_id, json.dumps({"type": "status", "state": state, "error": error}))

    # ---- one loop turn ----------------------------------------------------
    def step(self) -> bool:
        """Do a little work. Returns True if a frame was processed."""
        if self.done:
            return False
        now = time.time()
        if now >= self._next_house:
            self._next_house = now + 1.0
            if not self._housekeeping():
                return False
        try:
            frame = self.reader.read()
        except EndOfStream:
            self.finish("completed")
            return False
        except Exception as exc:
            self.finish("failed", f"Video source problem: {exc}")
            return False
        if frame is None:
            return False
        try:
            self._process(frame)
            self._errors = 0
        except Exception as exc:  # one bad frame must not kill the feed
            self._errors += 1
            log.exception("frame failed (session %s)", self.session_id)
            if self._errors >= 5:
                self.finish("failed", f"Processing keeps failing: {exc}")
        return True

    def _housekeeping(self) -> bool:
        if self.queue.stop_requested(self.session_id):
            self.finish("stopped")
            return False
        if not self.queue.refresh_owner(self.session_id, self.worker_id):
            log.warning("lost ownership of %s; letting go", self.session_id)
            self._abandon()
            return False
        state = self.reader.state
        if state != self._last_reader_state:
            self._last_reader_state = state
            self._publish_status("running" if state == "ok" else "reconnecting")
        if self.writer.due():
            try:
                self.writer.flush()
            except Exception:
                log.exception("database write failed; will retry")
        return True

    def _process(self, frame: Frame) -> None:
        started = time.time()
        queue_ms = max(0.0, (started - frame.received_at) * 1000)
        h, w = frame.image.shape[:2]
        if self._size != (w, h):
            self._size = (w, h)
            with self.engine.begin() as conn:
                conn.execute(
                    text("UPDATE sessions SET frame_width=:w, frame_height=:h WHERE id=:i"),
                    {"w": w, "h": h, "i": _uuid(self.session_id)},
                )
        t0 = time.perf_counter()
        detections = self.detector.detect(frame.image, self.conf)
        t1 = time.perf_counter()
        objects = self.tracker.update(detections, frame.image)
        t2 = time.perf_counter()
        self._infer_ms = (t1 - t0) * 1000
        track_ms = (t2 - t1) * 1000

        finished = time.time()
        self.writer.add_events(self.zone_monitor.update(finished, objects))
        self.writer.add(finished, frame.index, objects)
        self._frames_total += 1
        if self._last_done is not None and finished > self._last_done:
            inst = 1.0 / (finished - self._last_done)
            self._fps = inst if self._fps == 0 else 0.85 * self._fps + 0.15 * inst
        self._last_done = finished

        if self.record:
            if self.recorder is None:
                rec_dir = self.settings.resolve_dir(self.settings.recordings_dir)
                self.recorder = Recorder(rec_dir / f"{self.session_id}.mp4", self.reader.fps_hint or 10.0)
            self.recorder.write(frame.image, objects)

        if self.queue.has_listeners(self.session_id):
            self.queue.publish(self.session_id, json.dumps(self._message(frame, objects, w, h, queue_ms, track_ms)))

    def _message(
        self, frame: Frame, objects: list[TrackedObject], w: int, h: int, queue_ms: float, track_ms: float
    ) -> dict[str, Any]:
        msg: dict[str, Any] = {
            "type": "result",
            "session_id": self.session_id,
            "source_id": self.source_id,
            "frame_index": frame.index,
            "frame_id": frame.frame_id,
            "ts": time.time(),
            "width": w,
            "height": h,
            "objects": [
                {
                    "track_id": o.track_id,
                    "class_id": o.class_id,
                    "class_name": o.class_name,
                    "confidence": round(o.confidence, 4),
                    "box": [round(v, 5) for v in o.box],
                }
                for o in objects
            ],
            "metrics": {
                "fps": round(self._fps, 2),
                "infer_ms": round(self._infer_ms, 1),
                "track_ms": round(track_ms, 1),
                "queue_ms": round(queue_ms, 1),
                "server_latency_ms": round((time.time() - frame.received_at) * 1000, 1),
                "dropped_frames": int(self.reader.dropped),
                "frames_processed": self._frames_total,
            },
        }
        if self.settings.publish_preview and self.kind != "browser":
            msg["preview"] = self._preview(frame.image)
        return msg

    def _preview(self, image: np.ndarray) -> str:
        h, w = image.shape[:2]
        target = self.settings.preview_width
        if w > target:
            image = cv2.resize(image, (target, int(h * target / w)), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, self.settings.preview_quality])
        return base64.b64encode(buf.tobytes()).decode("ascii") if ok else ""

    # ---- finishing ---------------------------------------------------
    def _abandon(self) -> None:
        self.done = True
        self.reader.close()
        if self.recorder:
            self.recorder.close()

    def finish(self, status: str, error: str | None = None) -> None:
        if self.done:
            return
        self.done = True
        self.final_status = status
        try:
            self.writer.flush()
        except Exception:
            log.exception("final database write failed")
        self.reader.close()
        if self.recorder:
            self.recorder.close()
        try:
            self._set_status(status, error=error, ended=True)
        except Exception:
            log.exception("could not update session status")
        self._publish_status("ended" if status != "failed" else "failed", error)
        self.queue.release(self.session_id, self.worker_id)
        self.queue.clear_session(self.session_id)


def _uuid(value: str) -> uuid.UUID:
    return uuid.UUID(value)
