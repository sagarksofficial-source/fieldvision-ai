"""Integration tests: real PostgreSQL + Redis, with a fake detector so no model weights are needed."""

from __future__ import annotations

import csv
import io
import json
import os
import threading
import time
import uuid
from pathlib import Path

import cv2
import numpy as np
import pytest
import redis
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from starlette.websockets import WebSocketDisconnect

from app.config import Settings, get_settings
from app.db.cleanup import cleanup
from app.db.migrate import run_migrations
from app.db.session import get_engine
from app.main import create_app
from app.work_queue import WorkQueue, pack_frame
from app.workers.main import reap_orphans, worker_loop
from tests.conftest import RectDetector, make_video

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("clean_services")]


@pytest.fixture
def client(settings: Settings) -> TestClient:
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    client = TestClient(app)
    response = client.post(
        "/api/auth/bootstrap", json={"username": "integration-admin", "password": "integration-test-password"}
    )
    assert response.status_code == 201
    client.headers["Authorization"] = f"Bearer {response.json()['token']}"
    return client


def run_worker_until(settings: Settings, queue: WorkQueue, done, timeout: float = 40.0, **kw) -> None:  # type: ignore[no-untyped-def]
    stop = threading.Event()
    t = threading.Thread(
        target=worker_loop, args=("test-worker", settings, get_engine(), queue, RectDetector(), stop), daemon=True
    )
    t.start()
    end = time.time() + timeout
    while time.time() < end and not done():
        time.sleep(0.1)
    stop.set()
    t.join(timeout=15)


def session_status(sid: str) -> str:
    with get_engine().connect() as c:
        return str(c.execute(text("SELECT status FROM sessions WHERE id=:i"), {"i": uuid.UUID(sid)}).scalar_one())


# ---------------- database ----------------
def test_migrations_are_repeatable() -> None:
    assert run_migrations() == []  # already applied by the fixture, so nothing new
    with get_engine().connect() as c:
        tables = {r[0] for r in c.execute(text("SELECT tablename FROM pg_tables WHERE schemaname='public'"))}
    assert {
        "sources",
        "sessions",
        "detections",
        "tracks",
        "users",
        "auth_sessions",
        "zones",
        "analytics_events",
        "audit_logs",
        "schema_migrations",
    } <= tables


def test_constraints_reject_bad_data() -> None:
    eng = get_engine()
    with eng.begin() as c:
        src = c.execute(text("INSERT INTO sources(name, kind) VALUES ('s','browser') RETURNING id")).scalar_one()
        sess = c.execute(
            text("INSERT INTO sessions(source_id, model_name, conf_threshold) VALUES (:s,'m',0.3) RETURNING id"),
            {"s": src},
        ).scalar_one()
    base = {"s": sess, "src": src}
    bad_rows = [
        "1.5, 0.1, 0.1, 0.5, 0.5",  # confidence above 1
        "0.9, 0.5, 0.1, 0.2, 0.5",  # x2 <= x1
        "0.9, 0.1, 0.1, 1.5, 0.5",  # box outside the frame
    ]
    for values in bad_rows:
        with pytest.raises(IntegrityError), eng.begin() as c:
            c.execute(
                text(
                    "INSERT INTO detections(session_id, source_id, frame_index, ts, track_id, class_id, class_name,"
                    f" confidence, x1, y1, x2, y2) VALUES (:s,:src,0,now(),1,0,'p',{values})"
                ),
                base,
            )
    with pytest.raises(IntegrityError), eng.begin() as c:  # second live session for one source
        c.execute(text("INSERT INTO sessions(source_id, model_name, conf_threshold) VALUES (:s,'m',0.3)"), {"s": src})
        c.execute(text("INSERT INTO sessions(source_id, model_name, conf_threshold) VALUES (:s,'m',0.3)"), {"s": src})
    with pytest.raises(IntegrityError), eng.begin() as c:  # file source without a path
        c.execute(text("INSERT INTO sources(name, kind) VALUES ('f','file')"))


def test_retention_deletes_old_and_keeps_new() -> None:
    eng = get_engine()
    with eng.begin() as c:
        src = c.execute(text("INSERT INTO sources(name, kind) VALUES ('s','browser') RETURNING id")).scalar_one()
        old = c.execute(
            text(
                "INSERT INTO sessions(source_id, model_name, conf_threshold, status, created_at, started_at, ended_at)"
                " VALUES (:s,'m',0.3,'stopped', now()-interval '40 days', now()-interval '40 days', now()-interval '40 days')"
                " RETURNING id"
            ),
            {"s": src},
        ).scalar_one()
        new = c.execute(
            text(
                "INSERT INTO sessions(source_id, model_name, conf_threshold, status) VALUES (:s,'m',0.3,'running') RETURNING id"
            ),
            {"s": src},
        ).scalar_one()
        for sid, age in ((old, "40 days"), (new, "1 day")):
            c.execute(
                text(
                    "INSERT INTO detections(session_id, source_id, frame_index, ts, track_id, class_id, class_name,"
                    f" confidence, x1, y1, x2, y2) VALUES (:s,:src,0,now()-interval '{age}',1,0,'p',0.9,0.1,0.1,0.5,0.5)"
                ),
                {"s": sid, "src": src},
            )
    result = cleanup(eng, 30)
    assert result["detections_deleted"] == 1 and result["sessions_deleted"] == 1
    with eng.connect() as c:
        assert c.execute(text("SELECT count(*) FROM detections")).scalar_one() == 1
        assert c.execute(text("SELECT count(*) FROM sessions WHERE id=:i"), {"i": new}).scalar_one() == 1  # live kept
    with pytest.raises(Exception, match="retention_days"), eng.begin() as c:
        c.execute(text("SELECT * FROM fv_cleanup(0)"))


# ---------------- API ----------------
def test_source_and_session_lifecycle(client: TestClient) -> None:
    src = client.post("/api/sources", json={"name": "Laptop camera", "kind": "browser"}).json()
    assert client.get("/api/sources").json()[0]["id"] == src["id"]
    s1 = client.post("/api/sessions", json={"source_id": src["id"]})
    assert s1.status_code == 201 and s1.json()["status"] == "pending"
    assert client.post("/api/sessions", json={"source_id": src["id"]}).status_code == 409
    listed = client.get("/api/sources").json()[0]
    assert listed["active_session_id"] == s1.json()["id"]
    stopped = client.post(f"/api/sessions/{s1.json()['id']}/stop").json()
    assert stopped["status"] == "stopped"  # never picked up by a worker, so closed immediately
    assert client.post("/api/sessions", json={"source_id": src["id"]}).status_code == 201  # can start again
    assert client.post("/api/sessions", json={"source_id": str(uuid.uuid4())}).status_code == 404


def test_optional_sources_are_off_by_default(client: TestClient) -> None:
    assert client.post("/api/sources", json={"name": "cam", "kind": "rtsp", "uri": "rtsp://x/y"}).status_code == 403
    assert client.post("/api/sources", json={"name": "cam", "kind": "local"}).status_code == 403
    src = client.post("/api/sources", json={"name": "b", "kind": "browser"}).json()
    assert client.post("/api/sessions", json={"source_id": src["id"], "record_video": True}).status_code == 403


def test_rtsp_when_enabled_validates_and_masks(settings: Settings) -> None:
    s = settings.model_copy(update={"rtsp_enabled": True})
    app = create_app(s)
    app.dependency_overrides[get_settings] = lambda: s
    c = TestClient(app)
    assert c.post("/api/sources", json={"name": "c", "kind": "rtsp", "uri": "http://x"}).status_code == 422
    ok = c.post("/api/sources", json={"name": "c", "kind": "rtsp", "uri": "rtsp://admin:pw123@10.0.0.2/live"})
    assert ok.status_code == 201 and "pw123" not in ok.text and "admin:***@" in ok.json()["uri"]


def test_upload_rules(client: TestClient, settings: Settings, tmp_path: Path) -> None:
    video = make_video(tmp_path / "ok.avi", frames=10)
    good = client.post("/api/sources/upload", files={"file": ("ok.avi", video.read_bytes(), "video/x-msvideo")})
    assert good.status_code == 201 and good.json()["kind"] == "file" and good.json()["original_filename"] == "ok.avi"
    stored = list(Path(settings.upload_dir).glob("*.avi"))
    assert len(stored) == 1 and stored[0].name != "ok.avi"  # random name on disk
    bad_type = client.post("/api/sources/upload", files={"file": ("x.exe", b"MZ", "application/octet-stream")})
    assert bad_type.status_code == 415
    fake = client.post("/api/sources/upload", files={"file": ("fake.mp4", b"not a video" * 100, "video/mp4")})
    assert fake.status_code == 415 and len(list(Path(settings.upload_dir).glob("*"))) == 1  # junk file removed
    small = settings.model_copy(update={"max_upload_mb": 1})
    app = create_app(small)
    app.dependency_overrides[get_settings] = lambda: small
    big = TestClient(app).post("/api/sources/upload", files={"file": ("b.mp4", b"0" * 2_000_000, "video/mp4")})
    assert big.status_code == 413
    assert client.delete(f"/api/sources/{good.json()['id']}").status_code == 204
    assert list(Path(settings.upload_dir).glob("*.avi")) == []  # file removed with the source


def test_ingest_websocket_applies_backpressure(client: TestClient, queue: WorkQueue) -> None:
    src = client.post("/api/sources", json={"name": "cam", "kind": "browser"}).json()
    sid = client.post("/api/sessions", json={"source_id": src["id"]}).json()["id"]
    ok, jpg = cv2.imencode(".jpg", np.zeros((48, 64, 3), dtype=np.uint8))
    assert ok
    with client.websocket_connect(f"/ws/ingest/{sid}") as ws:
        for i in range(6):
            ws.send_bytes(i.to_bytes(4, "big") + jpg.tobytes())
        ws.send_bytes(b"\x00\x00\x00\x09" + b"not a jpeg")  # ignored
        time.sleep(0.5)
    length = queue.r.llen(f"fv:frames:{sid}")
    assert length <= 2  # QUEUE_MAX_FRAMES: older frames were dropped
    assert queue.dropped_total(sid) >= 4
    with pytest.raises(WebSocketDisconnect), client.websocket_connect(f"/ws/ingest/{uuid.uuid4()}"):  # unknown session
        pass


def test_ws_ticket_is_required_and_single_use(settings: Settings) -> None:
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    c = TestClient(app)
    bootstrap = c.post(
        "/api/auth/bootstrap", json={"username": "integration-admin", "password": "integration-test-password"}
    )
    assert bootstrap.status_code == 201
    c.headers["Authorization"] = f"Bearer {bootstrap.json()['token']}"
    sid = str(uuid.uuid4())
    with pytest.raises(WebSocketDisconnect), c.websocket_connect(f"/ws/live/{sid}"):  # no ticket: rejected
        pass
    ticket = c.post("/api/auth/ws-ticket").json()["ticket"]
    with c.websocket_connect(f"/ws/live/{sid}?ticket={ticket}"):
        pass
    with pytest.raises(WebSocketDisconnect), c.websocket_connect(f"/ws/live/{sid}?ticket={ticket}"):  # already used
        pass


def test_normal_user_can_use_sources_but_cannot_manage_them_or_accounts(client: TestClient) -> None:
    source = client.post("/api/sources", json={"name": "Shared camera", "kind": "browser"})
    assert source.status_code == 201
    new_user = client.post(
        "/api/admin/users",
        json={"username": "viewer", "password": "viewer-test-password", "role": "user"},
    )
    assert new_user.status_code == 201

    viewer = TestClient(client.app)
    login = viewer.post("/api/auth/login", json={"username": "viewer", "password": "viewer-test-password"})
    assert login.status_code == 200
    viewer.headers["Authorization"] = f"Bearer {login.json()['token']}"

    assert viewer.get("/api/sources").status_code == 200
    assert viewer.post("/api/sources", json={"name": "Blocked", "kind": "browser"}).status_code == 403
    assert viewer.delete(f"/api/sources/{source.json()['id']}").status_code == 403
    assert viewer.get("/api/admin/users").status_code == 403
    assert viewer.get("/api/admin/audit").status_code == 403
    assert viewer.post("/api/sessions", json={"source_id": source.json()["id"]}).status_code == 201
    assert viewer.get("/api/sessions").status_code == 200
    assert viewer.get("/api/export?format=json").status_code == 200
    assert viewer.get("/api/analytics/system").status_code == 200
    assert viewer.post(
        "/api/analytics/zones",
        json={
            "source_id": source.json()["id"],
            "name": "forbidden",
            "shape": "line",
            "rule": "count",
            "points": [[0.1, 0.2], [0.9, 0.8]],
        },
    ).status_code == 403


# ---------------- worker pipeline end to end ----------------
def _create_file_source(client: TestClient, video: Path, name: str) -> str:
    r = client.post(
        "/api/sources/upload", files={"file": (video.name, video.read_bytes(), "video/x-msvideo")}, data={"name": name}
    )
    assert r.status_code == 201
    return str(r.json()["id"])


def test_pipeline_tracks_stores_publishes_and_exports(
    client: TestClient, settings: Settings, queue: WorkQueue, tmp_path: Path
) -> None:
    src = _create_file_source(client, make_video(tmp_path / "a.avi", frames=40), "clip A")
    sid = client.post("/api/sessions", json={"source_id": src}).json()["id"]
    sub = redis.Redis.from_url(os.environ["REDIS_URL"]).pubsub()
    sub.subscribe(f"fv:live:{sid}")  # pretend a browser is watching
    run_worker_until(settings, queue, lambda: session_status(sid) in ("completed", "failed"))
    assert session_status(sid) == "completed"

    sess = client.get(f"/api/sessions/{sid}").json()
    assert sess["frames_processed"] == 40 and sess["frame_width"] == 320 and sess["worker_id"] == "test-worker"

    with get_engine().connect() as c:
        ids = {
            r[0]
            for r in c.execute(
                text("SELECT DISTINCT track_id FROM detections WHERE session_id=:i"), {"i": uuid.UUID(sid)}
            )
        }
        n = c.execute(text("SELECT count(*) FROM detections WHERE session_id=:i"), {"i": uuid.UUID(sid)}).scalar_one()
    assert len(ids) == 1 and n >= 36  # one object, one ID for the whole clip (first frames not yet confirmed)

    tracks = client.get(f"/api/sessions/{sid}/tracks").json()
    assert len(tracks) == 1 and tracks[0]["hits"] == n and tracks[0]["class_name"] == "box"
    xs = [p[1] for p in tracks[0]["trajectory"]]
    assert xs == sorted(xs) and xs[-1] - xs[0] > 0.5  # it moved left to right

    messages = []
    while (m := sub.get_message(timeout=0.2)) is not None:
        if m["type"] == "message":
            messages.append(json.loads(m["data"]))
    results = [m for m in messages if m["type"] == "result"]
    assert results and results[0]["preview"] and results[0]["metrics"]["fps"] >= 0
    assert results[-1]["objects"] and 0 <= results[-1]["objects"][0]["box"][0] < 1
    assert any(m["type"] == "status" and m["state"] == "ended" for m in messages)

    csv_text = client.get("/api/export", params={"session_id": sid, "format": "csv"}).text
    rows = list(csv.DictReader(io.StringIO(csv_text)))
    assert len(rows) == n and rows[0]["class_name"] == "box" and 0 < float(rows[0]["confidence"]) <= 1
    js = client.get("/api/export", params={"session_id": sid, "format": "json"}).json()
    assert len(js) == n and js[0]["session_id"] == sid
    assert len(client.get("/api/export", params={"source_id": src, "format": "json", "kind": "tracks"}).json()) == 1
    future = client.get("/api/export", params={"session_id": sid, "format": "json", "start": "2999-01-01T00:00:00Z"})
    assert future.json() == []  # time-range filter works
    assert (
        client.get("/api/export", params={"start": "2026-02-01T00:00:00Z", "end": "2026-01-01T00:00:00Z"}).status_code
        == 422
    )


def test_two_feeds_have_isolated_trackers(
    client: TestClient, settings: Settings, queue: WorkQueue, tmp_path: Path
) -> None:
    a = _create_file_source(client, make_video(tmp_path / "a.avi", frames=30), "A")
    b = _create_file_source(client, make_video(tmp_path / "b.avi", frames=30), "B")
    sa = client.post("/api/sessions", json={"source_id": a}).json()["id"]
    sb = client.post("/api/sessions", json={"source_id": b}).json()["id"]
    run_worker_until(settings, queue, lambda: all(session_status(s) in ("completed", "failed") for s in (sa, sb)))
    assert session_status(sa) == session_status(sb) == "completed"
    with get_engine().connect() as c:
        for sid, src in ((sa, a), (sb, b)):
            rows = c.execute(
                text("SELECT DISTINCT track_id, source_id FROM detections WHERE session_id=:i"), {"i": uuid.UUID(sid)}
            ).all()
            assert len(rows) == 1 and str(rows[0][1]) == src
            assert rows[0][0] == 1  # each feed starts its own IDs from 1: tracker state is not shared


def test_browser_frames_flow_through_worker(client: TestClient, settings: Settings, queue: WorkQueue) -> None:
    src = client.post("/api/sources", json={"name": "cam", "kind": "browser"}).json()
    sid = client.post("/api/sessions", json={"source_id": src["id"]}).json()["id"]
    stop = threading.Event()
    t = threading.Thread(
        target=worker_loop, args=("w-browser", settings, get_engine(), queue, RectDetector(), stop), daemon=True
    )
    t.start()
    for _ in range(50):
        if session_status(sid) == "running":
            break
        time.sleep(0.1)
    assert session_status(sid) == "running"
    for i in range(30):
        img = np.zeros((240, 320, 3), dtype=np.uint8)
        x = 10 + i * 5
        cv2.rectangle(img, (x, 90), (x + 60, 140), (255, 255, 255), -1)
        _, jpg = cv2.imencode(".jpg", img)
        queue.push_frame(sid, pack_frame(i, time.time(), jpg.tobytes()))
        time.sleep(0.12)
    r = client.post(f"/api/sessions/{sid}/stop")
    assert r.status_code == 200
    for _ in range(50):
        if session_status(sid) == "stopped":
            break
        time.sleep(0.1)
    stop.set()
    t.join(timeout=15)
    assert session_status(sid) == "stopped"
    with get_engine().connect() as c:
        n = c.execute(text("SELECT count(*) FROM detections WHERE session_id=:i"), {"i": uuid.UUID(sid)}).scalar_one()
    assert n >= 15


def test_orphaned_sessions_are_recovered(settings: Settings, queue: WorkQueue) -> None:
    eng = get_engine()
    with eng.begin() as c:
        src = c.execute(text("INSERT INTO sources(name, kind) VALUES ('s','browser') RETURNING id")).scalar_one()
        sid = c.execute(
            text(
                "INSERT INTO sessions(source_id, model_name, conf_threshold, status, started_at) VALUES (:s,'m',0.3,'running', now()) RETURNING id"
            ),
            {"s": src},
        ).scalar_one()
    s = str(sid)
    queue.claim(s, "dead-worker")
    assert reap_orphans(eng, queue, settings) == []  # owner still alive: leave it alone
    queue.r.delete(f"fv:owner:{s}")  # the worker "crashed": its ownership expired
    assert reap_orphans(eng, queue, settings) == [f"restarted {s}"]
    assert queue.pop_job() == {"type": "start", "session_id": s}
    with eng.begin() as c:
        # nobody claimed the restarted session for a while, and it already restarted too often
        c.execute(
            text("UPDATE sessions SET restarts=:n, created_at = now() - interval '60 seconds' WHERE id=:i"),
            {"n": settings.max_session_restarts, "i": sid},
        )
    assert reap_orphans(eng, queue, settings) == [f"failed {s}"]
    assert session_status(s) == "failed"


def test_cleanup_endpoint(client: TestClient) -> None:
    r = client.post("/api/maintenance/cleanup", params={"days": 30})
    assert r.status_code == 200 and set(r.json()) == {"detections_deleted", "tracks_deleted", "sessions_deleted"}
    assert client.post("/api/maintenance/cleanup", params={"days": 0}).status_code == 422


def test_health_reports_services(client: TestClient) -> None:
    body = client.get("/api/health").json()
    assert body["status"] == "ok" and body["database"] and body["redis"] and body["auth_required"] is True
