"""Test setup. Unit tests need nothing. Integration tests need PostgreSQL + Redis:

$env:TEST_DATABASE_URL = "postgresql+psycopg://fieldvision:PASSWORD@localhost:5432/fieldvision_test"
$env:TEST_REDIS_URL    = "redis://localhost:6379/15"
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import cv2
import numpy as np
import pytest

if os.environ.get("TEST_DATABASE_URL"):
    os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]
if os.environ.get("TEST_REDIS_URL"):
    os.environ["REDIS_URL"] = os.environ["TEST_REDIS_URL"]
os.environ.setdefault("TRACKER_EMBEDDER", "hist")
os.environ["APP_ENV"] = "development"

import redis  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.config import Settings  # noqa: E402
from app.db.migrate import run_migrations  # noqa: E402
from app.db.session import get_engine  # noqa: E402
from app.work_queue import WorkQueue  # noqa: E402
from app.workers.tracking import Detection  # noqa: E402


def services_available() -> bool:
    if not os.environ.get("TEST_DATABASE_URL"):
        return False
    try:
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
        redis.Redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379/0"), socket_connect_timeout=2).ping()
    except Exception:
        return False
    return True


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if services_available():
        return
    skip = pytest.mark.skip(reason="needs TEST_DATABASE_URL (PostgreSQL) and Redis; see tests/conftest.py")
    for item in items:
        if "integration" in item.keywords:
            item.add_marker(skip)


@pytest.fixture
def clean_services() -> Iterator[None]:
    run_migrations()
    client = redis.Redis.from_url(os.environ["REDIS_URL"])
    for k in client.scan_iter("fv:*"):
        client.delete(k)
    with get_engine().begin() as conn:
        conn.execute(text("TRUNCATE sources, users CASCADE"))
    yield
    for k in client.scan_iter("fv:*"):
        client.delete(k)


@pytest.fixture
def queue() -> WorkQueue:
    return WorkQueue(redis.Redis.from_url(os.environ["REDIS_URL"]), max_frames=2, owner_ttl=20)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        upload_dir=str(tmp_path / "uploads"),
        recordings_dir=str(tmp_path / "rec"),
        file_playback="asfast",
        tracker_embedder="hist",
        db_flush_seconds=0.2,
        app_env="development",
        rate_limit_per_minute=100000,
    )


def make_video(path: Path, frames: int = 40, size: tuple[int, int] = (320, 240), fps: int = 20) -> Path:
    """A black video with one white rectangle moving left to right (an easy thing to detect and track)."""
    w, h = size
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter.fourcc(*"MJPG"), fps, (w, h))
    for i in range(frames):
        img = np.zeros((h, w, 3), dtype=np.uint8)
        x = 10 + i * 5
        cv2.rectangle(img, (x, 90), (x + 60, 140), (255, 255, 255), -1)
        writer.write(img)
    writer.release()
    return path


class RectDetector:
    """Stands in for YOLO in tests: finds the bright rectangle. Lets tests run without model weights."""

    device = "cpu"

    def detect(self, image: np.ndarray, conf: float) -> list[Detection]:
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        _, mask = cv2.threshold(gray, 200, 255, cv2.THRESH_BINARY)
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        out = []
        for c in contours:
            x, y, w, h = cv2.boundingRect(c)
            if w * h > 200:
                out.append(Detection(float(x), float(y), float(x + w), float(y + h), 0.9, 0, "box"))
        return out
