"""Frame readers. Each one gives the worker a frame when one is ready, or None.

RedisFrameReader   browser camera frames waiting in Redis
FileReader         an uploaded video file, paced like a camera (skips frames when processing is slow)
LiveCaptureReader  RTSP / local camera read in a background thread; only the newest frame is kept
"""

from __future__ import annotations

import logging
import sys
import threading
import time
from dataclasses import dataclass

import cv2
import numpy as np

from app.work_queue import WorkQueue, unpack_frame

log = logging.getLogger("fieldvision.reader")


@dataclass
class Frame:
    index: int  # running number of frames given to the pipeline
    image: np.ndarray  # BGR picture
    received_at: float  # unix time the frame reached the server (or was read from the file)
    frame_id: int | None = None  # the browser's own frame number, echoed back for latency


class EndOfStream(Exception):
    """The video file has finished."""


class BaseReader:
    state = "ok"  # "ok" or "reconnecting"
    dropped = 0
    fps_hint: float | None = None

    def read(self) -> Frame | None:  # pragma: no cover - interface
        raise NotImplementedError

    def close(self) -> None:
        return None


class RedisFrameReader(BaseReader):
    def __init__(self, queue: WorkQueue, session_id: str) -> None:
        self.queue = queue
        self.session_id = session_id
        self._index = 0
        self._bad = 0

    @property
    def dropped(self) -> int:  # type: ignore[override]
        return self.queue.dropped_total(self.session_id)

    def read(self) -> Frame | None:
        blob = self.queue.pop_frame(self.session_id)
        if blob is None:
            return None
        try:
            frame_id, received_at, jpeg = unpack_frame(blob)
            image = cv2.imdecode(np.frombuffer(jpeg, dtype=np.uint8), cv2.IMREAD_COLOR)
        except ValueError:
            image = None
        if image is None:
            self._bad += 1
            return None
        frame = Frame(self._index, image, received_at, frame_id)
        self._index += 1
        return frame


class FileReader(BaseReader):
    def __init__(self, path: str, realtime: bool = True, loop: bool = False) -> None:
        self.cap = cv2.VideoCapture(path)
        if not self.cap.isOpened():
            raise FileNotFoundError(f"Could not open video file: {path}")
        fps = float(self.cap.get(cv2.CAP_PROP_FPS) or 0)
        self.fps_hint = fps if 1 <= fps <= 240 else 25.0
        self.realtime = realtime
        self.loop = loop
        self._start: float | None = None
        self._next = 0  # index of the next frame in the file
        self._given = 0
        self.dropped = 0

    def read(self) -> Frame | None:
        now = time.monotonic()
        if self._start is None:
            self._start = now
        if self.realtime:
            target = int((now - self._start) * (self.fps_hint or 25.0))
            if target < self._next:
                return None  # next picture is not due yet
            while self._next < target:  # processing is behind: skip frames like a live camera would
                if not self.cap.grab():
                    return self._ended()
                self._next += 1
                self.dropped += 1
        ok, image = self.cap.read()
        if not ok or image is None:
            return self._ended()
        self._next += 1
        frame = Frame(self._given, image, time.time())
        self._given += 1
        return frame

    def _ended(self) -> Frame | None:
        if self.loop:
            self.cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            self._start, self._next = None, 0
            return None
        raise EndOfStream

    def close(self) -> None:
        self.cap.release()


class LiveCaptureReader(BaseReader):
    """Reads RTSP or a local camera in a thread, keeps only the newest frame, and reconnects on failure."""

    def __init__(self, source: str, give_up_seconds: int = 120) -> None:
        self.source: str | int = int(source) if source.isdigit() else source
        self.give_up = give_up_seconds
        self.state = "reconnecting"
        self.dropped = 0
        self._lock = threading.Lock()
        self._latest: tuple[np.ndarray, float] | None = None
        self._stop = threading.Event()
        self._last_ok = time.monotonic()
        self._given = 0
        self._thread = threading.Thread(target=self._run, name="live-capture", daemon=True)
        self._thread.start()

    def _open(self) -> cv2.VideoCapture:
        if isinstance(self.source, str):
            return cv2.VideoCapture(self.source, cv2.CAP_FFMPEG)
        if sys.platform == "win32":  # DirectShow opens laptop cameras faster and more reliably on Windows
            return cv2.VideoCapture(self.source, cv2.CAP_DSHOW)
        return cv2.VideoCapture(self.source)

    def _run(self) -> None:
        backoff = 1.0
        while not self._stop.is_set():
            cap = self._open()
            if not cap.isOpened():
                self.state = "reconnecting"
                cap.release()
                self._stop.wait(backoff)
                backoff = min(backoff * 2, 10.0)
                continue
            backoff = 1.0
            while not self._stop.is_set():
                ok, image = cap.read()
                if not ok or image is None:
                    break
                self.state = "ok"
                self._last_ok = time.monotonic()
                with self._lock:
                    if self._latest is not None:
                        self.dropped += 1  # newest frame replaces one nobody read
                    self._latest = (image, time.time())
            cap.release()
            self.state = "reconnecting"

    def read(self) -> Frame | None:
        if time.monotonic() - self._last_ok > self.give_up and self.state != "ok":
            raise ConnectionError(f"No picture from the camera for {self.give_up} seconds")
        with self._lock:
            item, self._latest = self._latest, None
        if item is None:
            return None
        frame = Frame(self._given, item[0], item[1])
        self._given += 1
        return frame

    def close(self) -> None:
        self._stop.set()
        self._thread.join(timeout=3)
