"""Unit tests: no database, Redis or model needed."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.api.analytics import _pdf, _xlsx
from app.config import Settings, get_settings
from app.main import check_startup_config, create_app
from app.schemas import mask_uri
from app.security import RateLimiter, hash_password, require_user, verify_password
from app.seo import canonical_site_url
from app.work_queue import pack_frame, unpack_frame
from app.workers.readers import EndOfStream, FileReader
from app.workers.tracking import (
    MAX_TRAJECTORY_POINTS,
    Detection,
    HistoryBook,
    TrackedObject,
    Tracker,
    TrackHistory,
    histogram_embedding,
    tracks_to_objects,
)
from app.workers.zones import ZoneMonitor, point_in_polygon
from tests.conftest import make_video


def test_settings_lists_and_flags() -> None:
    s = Settings(allowed_video_extensions=".MP4, .avi ,", cors_origins="http://a, http://b")
    assert s.allowed_extensions == {".mp4", ".avi"}
    assert s.cors_origin_list == ["http://a", "http://b"]
    assert not Settings().allow_recording and not Settings().rtsp_enabled  # privacy defaults


def test_password_hashing() -> None:
    encoded = hash_password("correct horse battery staple")
    assert encoded.startswith("scrypt$") and encoded != "correct horse battery staple"
    assert verify_password("correct horse battery staple", encoded)
    assert not verify_password("incorrect password", encoded)


def _tracked(track_id: int, x: float, y: float) -> TrackedObject:
    return TrackedObject(track_id, 0, "person", 0.9, (x - 0.01, y - 0.01, x + 0.01, y + 0.01))


def test_polygon_zone_entry_exit_and_restricted_event() -> None:
    polygon = [[0.2, 0.2], [0.8, 0.2], [0.8, 0.8], [0.2, 0.8]]
    assert point_in_polygon((0.5, 0.5), polygon)
    assert not point_in_polygon((0.1, 0.1), polygon)
    monitor = ZoneMonitor(
        [
            {
                "id": "z1",
                "name": "Restricted",
                "shape": "polygon",
                "rule": "restricted",
                "points": polygon,
                "direction": "both",
                "dwell_seconds": 5,
            }
        ]
    )
    assert monitor.update(1, [_tracked(4, 0.1, 0.5)]) == []
    entered = monitor.update(2, [_tracked(4, 0.5, 0.5)])
    assert [event["kind"] for event in entered] == ["entry", "intrusion"]
    exited = monitor.update(3, [_tracked(4, 0.9, 0.5)])
    assert exited[0]["kind"] == "exit" and exited[0]["track_id"] == 4


def test_line_zone_counts_only_configured_direction() -> None:
    line = {
        "id": "line1",
        "name": "Gate",
        "shape": "line",
        "rule": "count",
        "points": [[0.5, 0.2], [0.5, 0.8]],
        "direction": "b_to_a",
        "dwell_seconds": 30,
    }
    monitor = ZoneMonitor([line])
    assert monitor.update(1, [_tracked(8, 0.4, 0.5)]) == []
    crossed = monitor.update(2, [_tracked(8, 0.6, 0.5)])
    assert len(crossed) == 1 and crossed[0]["kind"] == "line_crossing"
    assert crossed[0]["details"]["direction"] == "b_to_a"
    assert monitor.update(3, [_tracked(8, 0.4, 0.5)]) == []


def test_analytics_export_files_are_well_formed() -> None:
    workbook = _xlsx([["metric", "value"], ["detections", 12]])
    with ZipFile(BytesIO(workbook)) as archive:
        assert archive.testzip() is None
        assert "xl/worksheets/sheet1.xml" in archive.namelist()
        assert "<v>12</v>" in archive.read("xl/worksheets/sheet1.xml").decode()
    pdf = _pdf(["FieldVision report", "Detections: 12"])
    assert pdf.startswith(b"%PDF-1.4") and pdf.endswith(b"%%EOF")


def test_rate_limiter_blocks_then_recovers() -> None:
    rl = RateLimiter(3)
    assert all(rl.allow("a", now=0.0 + i) for i in range(3))
    assert not rl.allow("a", now=4.0)
    assert rl.allow("b", now=4.0)  # other clients unaffected
    assert rl.allow("a", now=70.0)  # window passed


def test_mask_uri_hides_password() -> None:
    assert mask_uri("rtsp://admin:hunter2@192.168.1.5/stream") == "rtsp://admin:***@192.168.1.5/stream"
    assert mask_uri("rtsp://192.168.1.5/stream") == "rtsp://192.168.1.5/stream"
    assert mask_uri(None) is None


def test_frame_pack_roundtrip_and_errors() -> None:
    blob = pack_frame(7, 123.5, b"\xff\xd8jpeg")
    assert unpack_frame(blob) == (7, 123.5, b"\xff\xd8jpeg")
    with pytest.raises(ValueError):
        unpack_frame(b"short")


def test_trajectory_stays_bounded() -> None:
    h = TrackHistory(1, "s", "person", 0.0, 0.0)
    for i in range(MAX_TRAJECTORY_POINTS * 5):
        h.add(float(i), 0.5, 0.5, "person")
    assert len(h.points) <= MAX_TRAJECTORY_POINTS
    assert h.hits == MAX_TRAJECTORY_POINTS * 5 and h.stride > 1


def test_history_book_rows_only_when_dirty() -> None:
    book = HistoryBook("src")
    book.update(10.0, [TrackedObject(3, 0, "car", 0.8, (0.1, 0.1, 0.3, 0.3))])
    rows = book.dirty_rows("sess")
    assert len(rows) == 1 and rows[0]["track_id"] == 3 and rows[0]["trajectory"][0][1:] == [0.2, 0.2]
    assert book.dirty_rows("sess") == []


def _fake_track(
    track_id: int, confirmed: bool = True, missed: int = 0, label: str | None = "2|car", box=(10, 10, 50, 50)
):
    return SimpleNamespace(
        track_id=track_id,
        time_since_update=missed,
        is_confirmed=lambda: confirmed,
        get_det_class=lambda: label,
        get_det_conf=lambda: 0.77,
        to_ltrb=lambda: box,
    )


def test_tracks_to_objects_filters_and_normalises() -> None:
    tracks = [
        _fake_track(1),
        _fake_track(2, confirmed=False),
        _fake_track(3, missed=2),
        _fake_track(4, box=(-20, -5, 200, 100)),
    ]
    objs = tracks_to_objects(tracks, 100, 100)
    assert [o.track_id for o in objs] == [1, 4]
    assert objs[0].class_id == 2 and objs[0].class_name == "car" and objs[0].box == (0.1, 0.1, 0.5, 0.5)
    assert objs[1].box == (0.0, 0.0, 1.0, 1.0)  # clipped into the frame


def test_histogram_embedding_is_unit_length() -> None:
    img = np.random.default_rng(0).integers(0, 255, (120, 160, 3), dtype=np.uint8)
    v = histogram_embedding(img, (10, 10, 60, 90))
    assert v.shape == (128,) and abs(float(np.linalg.norm(v)) - 1.0) < 1e-4
    assert histogram_embedding(img, (500, 500, 510, 510)).shape == (128,)  # box outside frame is safe


def test_tracker_keeps_identity_and_isolates_state() -> None:
    def frame(x: int) -> np.ndarray:
        img = np.zeros((240, 320, 3), dtype=np.uint8)
        img[90:140, x : x + 60] = 255
        return img

    a = Tracker("hist", max_age=30, n_init=3)
    b = Tracker("hist", max_age=30, n_init=3)
    ids_a: set[int] = set()
    for i in range(10):
        x = 10 + i * 5
        det = [Detection(x, 90, x + 60, 140, 0.9, 0, "box")]
        ids_a |= {o.track_id for o in a.update(det, frame(x))}
    assert len(ids_a) == 1  # one object, one stable ID
    first_b = b.update([Detection(10, 90, 70, 140, 0.9, 0, "box")], frame(10))
    assert first_b == []  # b has its own state: nothing is confirmed yet after one frame


def test_file_reader_asfast_reads_all_then_ends(tmp_path: Path) -> None:
    path = make_video(tmp_path / "v.avi", frames=12)
    reader = FileReader(str(path), realtime=False)
    n = 0
    with pytest.raises(EndOfStream):
        while True:
            if reader.read() is not None:
                n += 1
    assert n == 12
    reader.close()


def test_file_reader_realtime_skips_when_slow(tmp_path: Path) -> None:
    import time

    path = make_video(tmp_path / "v.avi", frames=40, fps=20)
    reader = FileReader(str(path), realtime=True)
    assert reader.read() is not None  # first frame is immediate
    time.sleep(0.5)  # pretend the detector was slow: about 10 frames pass
    assert reader.read() is not None
    assert reader.dropped >= 5
    reader.close()


def test_file_reader_missing_file() -> None:
    with pytest.raises(FileNotFoundError):
        FileReader("/no/such/file.mp4")


def test_production_uses_account_authentication() -> None:
    check_startup_config(Settings(app_env="production"))


def _client(**kw: object) -> TestClient:
    s = Settings(**kw)  # type: ignore[arg-type]
    app = create_app(s)
    app.dependency_overrides[get_settings] = lambda: s
    return TestClient(app)


def test_robots_and_sitemap() -> None:
    c = _client(public_base_url="")
    assert "Disallow: /api/" in c.get("/robots.txt").text and "Sitemap" not in c.get("/robots.txt").text
    assert c.get("/sitemap.xml").status_code == 404  # never invent a domain
    c2 = _client(public_base_url="https://example.org/")
    assert "Sitemap: https://example.org/sitemap.xml" in c2.get("/robots.txt").text
    assert "<loc>https://example.org/</loc>" in c2.get("/sitemap.xml").text
    assert canonical_site_url("https://example.org/") == "https://example.org/"
    invalid = _client(public_base_url="http://example.org")
    assert invalid.get("/sitemap.xml").status_code == 404
    assert canonical_site_url("http://example.org") is None


def test_auth_required_and_security_headers() -> None:
    c = _client()
    assert c.get("/api/config").status_code == 401
    c.app.dependency_overrides[require_user] = lambda: SimpleNamespace(role="user")
    ok = c.get("/api/config")
    assert ok.status_code == 200 and ok.json()["rtsp_enabled"] is False and ok.json()["allow_recording"] is False
    assert ok.headers["x-content-type-options"] == "nosniff" and "camera=(self)" in ok.headers["permissions-policy"]


def test_rate_limit_returns_429() -> None:
    c = _client(rate_limit_per_minute=3)
    codes = [c.get("/api/config").status_code for _ in range(5)]
    assert codes[:3] == [401, 401, 401] and codes[3:] == [429, 429]
