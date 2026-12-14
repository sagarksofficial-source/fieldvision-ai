"""End-to-end smoke test: API + worker + database + Redis + real YOLOv8 + Deep SORT.

    python scripts/smoke_test.py                 # starts its own API and worker, then stops them
    python scripts/smoke_test.py --base-url http://127.0.0.1:8000   # test servers you already started

It uploads a sample video, starts a session, reads live results over the WebSocket, exports CSV, and prints
numbers it MEASURED (nothing is estimated). Run it from the project root with the virtual environment active.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import io
import json
import os
import platform
import statistics
import subprocess
import sys
import time
from pathlib import Path

import httpx
import websockets

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"


def wait_for(fn, timeout: float, what: str):  # type: ignore[no-untyped-def]
    end = time.time() + timeout
    last: Exception | None = None
    while time.time() < end:
        try:
            value = fn()
            if value:
                return value
        except Exception as exc:  # noqa: BLE001 - keep waiting
            last = exc
        time.sleep(1)
    raise SystemExit(f"FAILED: timed out waiting for {what}. Last error: {last}")


async def read_live(ws_url: str, max_seconds: float) -> list[dict]:
    results: list[dict] = []
    end = time.time() + max_seconds
    async with websockets.connect(ws_url, max_size=8_000_000) as ws:
        while time.time() < end:
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=5)
            except TimeoutError:
                continue
            msg = json.loads(raw)
            if msg.get("type") == "result":
                results.append(msg)
            elif msg.get("type") == "status" and msg.get("state") in ("ended", "failed"):
                results.append(msg)
                break
    return results


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default=None)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--video", default=str(ROOT / "storage" / "sample.mp4"))
    ap.add_argument("--token", default=os.environ.get("API_ACCESS_TOKEN", ""))
    ap.add_argument("--max-seconds", type=float, default=120)
    ap.add_argument("--feeds", type=int, default=1, help="how many copies of the video to run at the same time")
    args = ap.parse_args()

    procs: list[subprocess.Popen] = []
    base = args.base_url or f"http://127.0.0.1:{args.port}"
    headers = {"Authorization": f"Bearer {args.token}"} if args.token else {}
    try:
        video = Path(args.video)
        if not video.exists():
            subprocess.run([sys.executable, str(ROOT / "scripts" / "make_sample_video.py"), "--out", str(video)], check=True)
        if not args.base_url:
            subprocess.run([sys.executable, "-m", "app.db.migrate"], cwd=BACKEND, check=True)
            procs.append(subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(args.port)], cwd=BACKEND))  # fmt: skip
            procs.append(subprocess.Popen([sys.executable, "-m", "app.workers.main", "--workers", "1"], cwd=BACKEND))

        with httpx.Client(base_url=base, headers=headers, timeout=60) as http:
            health = wait_for(lambda: http.get("/api/health").json(), 60, "the API")
            assert health["database"] and health["redis"], f"database/redis not ready: {health}"
            workers = wait_for(lambda: http.get("/api/workers").json(), 240, "a worker (first run downloads the model)")
            print("Worker:", json.dumps(workers[0]))

            session_ids = []
            for n in range(args.feeds):
                with video.open("rb") as fh:
                    src = http.post(
                        "/api/sources/upload", files={"file": (video.name, fh, "video/mp4")}, data={"name": f"Smoke test {n + 1}"}
                    )
                src.raise_for_status()
                sess = http.post("/api/sessions", json={"source_id": src.json()["id"]})
                sess.raise_for_status()
                session_ids.append(sess.json()["id"])
            ws_base = base.replace("http://", "ws://").replace("https://", "wss://")
            tickets = [http.post("/api/auth/ws-ticket").json()["ticket"] for _ in session_ids]

            async def read_all() -> list[list[dict]]:
                return await asyncio.gather(
                    *[read_live(f"{ws_base}/ws/live/{sid}?ticket={t}", args.max_seconds) for sid, t in zip(session_ids, tickets, strict=True)]
                )

            all_msgs = asyncio.run(read_all())
            finals, all_rows, all_tracks = [], [], []
            for sid in session_ids:
                finals.append(
                    wait_for(
                        lambda sid=sid: (s := http.get(f"/api/sessions/{sid}").json())["status"] in ("completed", "failed", "stopped") and s,
                        60, "the session to finish")  # fmt: skip
                )
                export = http.get("/api/export", params={"session_id": sid, "format": "csv"})
                all_rows.append(list(csv.DictReader(io.StringIO(export.text))))
                all_tracks.append(http.get(f"/api/sessions/{sid}/tracks").json())
        msgs = [m for feed in all_msgs for m in feed]
        final = finals[0]
        rows = [r for feed in all_rows for r in feed]
        tracks = [t for feed in all_tracks for t in feed]

        results = [m for m in msgs if m.get("type") == "result"]
        infer = [m["metrics"]["infer_ms"] for m in results]
        fps = [m["metrics"]["fps"] for m in results if m["metrics"]["fps"] > 0]
        lat = [m["metrics"]["server_latency_ms"] for m in results]
        report = {
            "feeds": args.feeds,
            "session_statuses": [f["status"] for f in finals],
            "frames_processed_by_worker_per_feed": [f["frames_processed"] for f in finals],
            "rows_per_feed": [len(r) for r in all_rows],
            "track_ids_per_feed": [sorted({t["track_id"] for t in feed}) for feed in all_tracks],
            "live_results_received": len(results),
            "detections_rows_in_database_export": len(rows),
            "tracks_in_database": len(tracks),
            "unique_classes": sorted({r["class_name"] for r in rows}),
            "measured_infer_ms_mean": round(statistics.mean(infer), 1) if infer else None,
            "measured_worker_fps_last": fps[-1] if fps else None,
            "measured_server_latency_ms_median": round(statistics.median(lat), 1) if lat else None,
            "hardware": {"platform": platform.platform(), "processor": platform.processor(), "cpu_count": os.cpu_count(),
                         "worker": workers[0].get("device"), "model": workers[0].get("model")},  # fmt: skip
        }
        print(json.dumps(report, indent=2))
        problems = []
        for f in finals:
            if f["status"] != "completed":
                problems.append(f"session ended as {f['status']}: {f.get('error')}")
        if not results:
            problems.append("no live results were received")
        if not rows:
            problems.append("nothing was stored in the database (the sample photo should contain a bus and people)")
        if problems:
            print("SMOKE TEST FAILED:\n - " + "\n - ".join(problems))
            return 1
        print("SMOKE TEST PASSED")
        return 0
    finally:
        for p in procs:
            p.terminate()
        for p in procs:
            try:
                p.wait(timeout=30)
            except subprocess.TimeoutExpired:
                p.kill()


if __name__ == "__main__":
    sys.exit(main())
