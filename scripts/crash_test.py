"""Worker-crash test: kills a worker process in the middle of a session and checks that the system recovers.

    python scripts/crash_test.py

Expected: the supervisor starts a new worker, the dead worker's session goes back in the queue (restarts = 1),
and a worker finishes it. Uses a longer sample video so there is time to crash the worker.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
PORT = 8767


def until(fn, timeout: float, what: str):  # type: ignore[no-untyped-def]
    end = time.time() + timeout
    while time.time() < end:
        try:
            value = fn()
            if value:
                return value
        except Exception:  # noqa: BLE001 - keep waiting
            pass
        time.sleep(0.5)
    raise SystemExit(f"FAILED: timed out waiting for {what}")


def main() -> int:
    video = ROOT / "storage" / "sample_long.mp4"
    if not video.exists():
        subprocess.run([sys.executable, str(ROOT / "scripts" / "make_sample_video.py"), "--out", str(video), "--frames", "450"], check=True)
    env = {**os.environ, "OWNER_TTL_SECONDS": "8"}  # short ownership time so recovery is quick in this test
    subprocess.run([sys.executable, "-m", "app.db.migrate"], cwd=BACKEND, check=True, env=env)
    api = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(PORT)], cwd=BACKEND, env=env)
    sup = subprocess.Popen([sys.executable, "-m", "app.workers.main", "--workers", "1"], cwd=BACKEND, env=env)
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{PORT}", timeout=60) as http:
            until(lambda: http.get("/api/health").json()["status"] == "ok", 60, "the API")
            first = until(lambda: http.get("/api/workers").json(), 240, "a worker")[0]
            with video.open("rb") as fh:
                src = http.post("/api/sources/upload", files={"file": (video.name, fh, "video/mp4")}).json()
            sid = http.post("/api/sessions", json={"source_id": src["id"]}).json()["id"]
            until(lambda: http.get(f"/api/sessions/{sid}").json()["frames_processed"] >= 5, 120, "the session to process frames")
            print(f"Killing worker pid {first['pid']} in the middle of the session...")
            os.kill(first["pid"], signal.SIGKILL if hasattr(signal, "SIGKILL") else signal.SIGTERM)
            restarted = until(lambda: (s := http.get(f"/api/sessions/{sid}").json())["restarts"] >= 1 and s, 120, "the session to be restarted")
            new_worker = until(lambda: [w for w in http.get("/api/workers").json() if w["pid"] != first["pid"]], 120, "a new worker")
            done = until(lambda: (s := http.get(f"/api/sessions/{sid}").json())["status"] in ("completed", "failed") and s, 240, "the session to finish")
            report = {
                "killed_worker_pid": first["pid"],
                "new_worker_pid": new_worker[0]["pid"],
                "restarts_recorded": restarted["restarts"],
                "final_status": done["status"],
                "final_worker": done["worker_id"],
            }
            print(json.dumps(report, indent=2))
            ok = done["status"] == "completed" and restarted["restarts"] >= 1 and new_worker[0]["pid"] != first["pid"]
            print("CRASH RECOVERY TEST PASSED" if ok else "CRASH RECOVERY TEST FAILED")
            return 0 if ok else 1
    finally:
        for p in (sup, api):
            p.terminate()
        for p in (sup, api):
            try:
                p.wait(timeout=30)
            except subprocess.TimeoutExpired:
                p.kill()


if __name__ == "__main__":
    sys.exit(main())
