"""Worker processes and their supervisor.

    python -m app.workers.main                 # supervisor starts NUM_WORKERS worker processes
    python -m app.workers.main --workers 2

The supervisor (1) restarts a worker that crashed, (2) puts sessions of a dead worker back in the queue,
and (3) runs the retention cleanup. Worker processes use "spawn", which is how Windows starts processes.
"""

from __future__ import annotations

import argparse
import logging
import multiprocessing as mp
import os
import signal
import sys
import threading
import time
import uuid
from multiprocessing.synchronize import Event as MpEvent
from typing import Any

import redis
from sqlalchemy import Engine, text

from app.config import Settings, get_settings
from app.db.cleanup import cleanup
from app.db.session import get_engine
from app.work_queue import WorkQueue
from app.workers.pipeline import SessionRunner
from app.workers.tracking import DetectorLike

log = logging.getLogger("fieldvision.worker")
PENDING_GRACE_SECONDS = 20


def make_queue(settings: Settings) -> WorkQueue:
    client = redis.Redis.from_url(settings.redis_url, socket_connect_timeout=5)
    return WorkQueue(client, max_frames=settings.queue_max_frames, owner_ttl=settings.owner_ttl_seconds)


def worker_loop(
    worker_id: str,
    settings: Settings,
    engine: Engine,
    queue: WorkQueue,
    detector: DetectorLike,
    shutdown: threading.Event | MpEvent,
    max_loops: int | None = None,
) -> None:
    """Round-robin over the sessions this worker owns. Separated from process setup so tests can run it."""
    runners: list[SessionRunner] = []
    started = time.time()
    next_beat = 0.0
    loops = 0
    while not shutdown.is_set():
        loops += 1
        if max_loops is not None and loops > max_loops:
            break
        progressed = False
        if len(runners) < settings.max_sessions_per_worker:
            job = queue.pop_job()
            if job and job.get("type") == "start":
                progressed = True
                sid = str(job.get("session_id", ""))
                if sid and queue.claim(sid, worker_id):
                    try:
                        runners.append(SessionRunner(sid, settings, engine, queue, detector, worker_id))
                        log.info("started session %s", sid)
                    except Exception:
                        log.exception("could not start session %s", sid)
                        _mark_failed(engine, sid, "Could not start the session (see worker log)")
                        queue.release(sid, worker_id)
        for runner in list(runners):
            try:
                progressed |= runner.step()
            except Exception as exc:
                log.exception("runner crashed")
                runner.finish("failed", f"Internal error: {exc}")
            if runner.done:
                runners.remove(runner)
        now = time.time()
        if now >= next_beat:
            next_beat = now + 3
            queue.heartbeat(
                worker_id,
                {
                    "worker_id": worker_id,
                    "pid": os.getpid(),
                    "started_at": started,
                    "last_seen": now,
                    "sessions": [r.session_id for r in runners],
                    "capacity": settings.max_sessions_per_worker,
                    "model": settings.model_name,
                    "device": getattr(detector, "device", "unknown"),
                },
            )
        if not progressed:
            time.sleep(0.005)
    for runner in runners:  # graceful shutdown: save everything and close the sessions
        runner.finish("stopped")


def _mark_failed(engine: Engine, sid: str, message: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE sessions SET status='failed', error=:m, ended_at=now() "
                 "WHERE id=:i AND status IN ('pending','running','stopping')"),
            {"m": message, "i": uuid.UUID(sid)},
        )  # fmt: skip


def worker_main(index: int, shutdown: MpEvent) -> None:
    """Entry point of one worker process."""
    settings = get_settings()
    logging.basicConfig(level=logging.INFO, format=f"%(asctime)s [worker-{index}] %(levelname)s %(message)s")
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # the supervisor decides when to stop (Ctrl+C reaches everyone)
    import torch

    threads = settings.torch_threads or max(1, (os.cpu_count() or 2) // max(1, settings.num_workers))
    torch.set_num_threads(threads)
    from app.workers.tracking import YoloDetector

    worker_id = f"w{index}-{os.getpid()}"
    detector = YoloDetector(settings.model_name, settings.device, settings.image_size, settings.iou_threshold)
    log.info(
        "worker %s ready: model=%s device=%s torch_threads=%d", worker_id, settings.model_name, detector.device, threads
    )
    worker_loop(worker_id, settings, get_engine(), make_queue(settings), detector, shutdown)
    log.info("worker %s stopped", worker_id)


def reap_orphans(engine: Engine, queue: WorkQueue, settings: Settings) -> list[str]:
    """Find sessions whose worker disappeared. Restart them (new tracker, new track IDs) or close them."""
    actions: list[str] = []
    with engine.begin() as conn:
        rows = conn.execute(
            text("SELECT id, status, restarts, EXTRACT(EPOCH FROM (now() - created_at)) AS age "
                 "FROM sessions WHERE status IN ('pending','running','stopping')")
        ).all()  # fmt: skip
        for sid_uuid, status, restarts, age in rows:
            sid = str(sid_uuid)
            if queue.owner(sid) is not None:
                continue
            if status == "pending" and age < PENDING_GRACE_SECONDS:
                continue
            if status == "stopping" or queue.stop_requested(sid):
                conn.execute(text("UPDATE sessions SET status='stopped', ended_at=now() WHERE id=:i"), {"i": sid_uuid})
                queue.clear_session(sid)
                actions.append(f"closed {sid}")
            elif restarts >= settings.max_session_restarts:
                conn.execute(
                    text("UPDATE sessions SET status='failed', ended_at=now(), error=:m WHERE id=:i"),
                    {"m": "The worker stopped too many times", "i": sid_uuid},
                )
                actions.append(f"failed {sid}")
            else:
                conn.execute(
                    text("UPDATE sessions SET status='pending', restarts=restarts+1 WHERE id=:i"), {"i": sid_uuid}
                )
                queue.enqueue_start(sid)
                actions.append(f"restarted {sid}")
    return actions


def supervise(settings: Settings, workers: int) -> None:
    ctx = mp.get_context("spawn")
    shutdown = ctx.Event()
    engine = get_engine()
    queue = make_queue(settings)
    procs: dict[int, Any] = {}
    last_start: dict[int, float] = {}

    def start(i: int) -> None:
        p = ctx.Process(target=worker_main, args=(i, shutdown), name=f"fv-worker-{i}")
        p.start()
        procs[i] = p
        last_start[i] = time.time()
        log.info("started worker process %d (pid %s)", i, p.pid)

    def request_stop(*_: object) -> None:
        shutdown.set()

    signal.signal(signal.SIGINT, request_stop)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, request_stop)

    for i in range(workers):
        start(i)
    next_reap = next_cleanup = 0.0
    try:
        while not shutdown.is_set():
            now = time.time()
            for i, p in list(procs.items()):
                if not p.is_alive() and now - last_start[i] > 5:
                    log.error("worker %d died (exit code %s); restarting", i, p.exitcode)
                    start(i)
            if now >= next_reap:
                next_reap = now + 5
                try:
                    for action in reap_orphans(engine, queue, settings):
                        log.warning("recovery: %s", action)
                except Exception:
                    log.exception("recovery check failed")
            if settings.retention_days > 0 and now >= next_cleanup:
                next_cleanup = now + settings.retention_interval_hours * 3600
                try:
                    log.info("retention cleanup: %s", cleanup(engine, settings.retention_days))
                except Exception:
                    log.exception("retention cleanup failed")
            time.sleep(0.5)
    finally:
        shutdown.set()
        log.info("stopping workers...")
        for p in procs.values():
            p.join(timeout=20)
            if p.is_alive():
                p.terminate()


def main() -> int:
    settings = get_settings()
    parser = argparse.ArgumentParser(description="FieldVision AI worker supervisor")
    parser.add_argument("--workers", type=int, default=settings.num_workers)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [supervisor] %(levelname)s %(message)s")
    supervise(settings, max(1, args.workers))
    return 0


if __name__ == "__main__":
    sys.exit(main())
