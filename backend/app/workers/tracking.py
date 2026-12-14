"""Detector (YOLOv8) and tracker (Deep SORT) wrappers, plus the per-track history used for trajectories."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

import cv2
import numpy as np

MAX_TRAJECTORY_POINTS = 300


@dataclass
class Detection:
    x1: float
    y1: float
    x2: float
    y2: float
    confidence: float
    class_id: int
    class_name: str


@dataclass
class TrackedObject:
    track_id: int
    class_id: int
    class_name: str
    confidence: float
    box: tuple[float, float, float, float]  # normalised 0..1 (x1, y1, x2, y2)


class DetectorLike(Protocol):
    def detect(self, image: np.ndarray, conf: float) -> list[Detection]: ...


class YoloDetector:
    """YOLOv8 through Ultralytics. One model is shared by all sessions of a worker process."""

    def __init__(self, model_name: str, device: str, image_size: int, iou: float) -> None:
        import torch
        from ultralytics import YOLO

        if device == "auto":
            device = "cuda" if torch.cuda.is_available() else "cpu"
        self.device = device
        self.image_size = image_size
        self.iou = iou
        self.model = YOLO(model_name)  # downloads the weights on first use if they are not on disk
        # The very first inference is slow (PyTorch sets itself up). Do it now so the first real frame is not delayed.
        blank = np.zeros((image_size, image_size, 3), dtype=np.uint8)
        self.model.predict(blank, imgsz=image_size, device=self.device, verbose=False)

    def detect(self, image: np.ndarray, conf: float) -> list[Detection]:
        results: Any = self.model.predict(
            image, imgsz=self.image_size, conf=conf, iou=self.iou, device=self.device, verbose=False
        )
        result: Any = results[0]
        boxes: Any = result.boxes
        if boxes is None or len(boxes) == 0:
            return []
        xyxy = boxes.xyxy.cpu().numpy()
        confs = boxes.conf.cpu().numpy()
        classes = boxes.cls.cpu().numpy().astype(int)
        names = result.names
        return [
            Detection(float(b[0]), float(b[1]), float(b[2]), float(b[3]), float(c), int(k), str(names[int(k)]))
            for b, c, k in zip(xyxy, confs, classes, strict=True)
        ]


def histogram_embedding(image: np.ndarray, box: tuple[int, int, int, int]) -> np.ndarray:
    """Cheap appearance feature: a normalised HSV colour histogram of the object's crop."""
    x1, y1, x2, y2 = box
    crop = image[max(0, y1) : max(y1 + 1, y2), max(0, x1) : max(x1 + 1, x2)]
    if crop.size == 0:
        return np.ones(128, dtype=np.float32) / np.sqrt(128)
    hsv = cv2.cvtColor(cv2.resize(crop, (32, 64)), cv2.COLOR_BGR2HSV)
    hist = cv2.calcHist([hsv], [0, 1], None, [16, 8], [0, 180, 0, 256]).flatten().astype(np.float32)
    norm = float(np.linalg.norm(hist))
    return hist / norm if norm > 0 else np.ones(128, dtype=np.float32) / np.sqrt(128)


class Tracker:
    """One Deep SORT instance per session, so tracker state is never shared between feeds."""

    def __init__(self, embedder: str, max_age: int, n_init: int, use_gpu: bool = False) -> None:
        from deep_sort_realtime.deepsort_tracker import DeepSort

        self.embedder = embedder.lower()
        if self.embedder == "hist":
            self._ds = DeepSort(max_age=max_age, n_init=n_init, embedder=None, max_cosine_distance=0.3)
        else:
            self._ds = DeepSort(
                max_age=max_age, n_init=n_init, embedder="mobilenet", half=False, bgr=True, embedder_gpu=use_gpu
            )

    def update(self, detections: list[Detection], image: np.ndarray) -> list[TrackedObject]:
        h, w = image.shape[:2]
        raw = [
            ([d.x1, d.y1, d.x2 - d.x1, d.y2 - d.y1], d.confidence, f"{d.class_id}|{d.class_name}")
            for d in detections
            if d.x2 > d.x1 and d.y2 > d.y1
        ]
        if self.embedder == "hist":
            embeds = [
                histogram_embedding(image, (int(r[0][0]), int(r[0][1]), int(r[0][0] + r[0][2]), int(r[0][1] + r[0][3])))
                for r in raw
            ]
            tracks = self._ds.update_tracks(raw, embeds=embeds) if raw else self._ds.update_tracks([], embeds=[])
        else:
            tracks = self._ds.update_tracks(raw, frame=image)
        return tracks_to_objects(tracks, w, h)


def tracks_to_objects(tracks: list[Any], width: int, height: int) -> list[TrackedObject]:
    """Keep only confirmed tracks that were matched to a detection in this very frame."""
    out: list[TrackedObject] = []
    for t in tracks:
        if not t.is_confirmed() or t.time_since_update != 0:
            continue
        label = t.get_det_class()
        conf = t.get_det_conf()
        if label is None or conf is None:
            continue
        class_id_text, _, class_name = str(label).partition("|")
        try:
            class_id = int(class_id_text)
        except ValueError:
            class_id, class_name = 0, str(label)
        left, top, right, bottom = (float(v) for v in t.to_ltrb())
        x1, x2 = sorted((min(max(left / width, 0.0), 1.0), min(max(right / width, 0.0), 1.0)))
        y1, y2 = sorted((min(max(top / height, 0.0), 1.0), min(max(bottom / height, 0.0), 1.0)))
        if x2 - x1 < 1e-4 or y2 - y1 < 1e-4:
            continue
        out.append(TrackedObject(int(t.track_id), class_id, class_name, float(conf), (x1, y1, x2, y2)))
    return out


@dataclass
class TrackHistory:
    track_id: int
    source_id: str
    class_name: str
    first_seen: float
    last_seen: float
    hits: int = 0
    points: list[list[float]] = field(default_factory=list)
    stride: int = 1
    dirty: bool = True

    def add(self, ts: float, cx: float, cy: float, class_name: str) -> None:
        self.last_seen = ts
        self.class_name = class_name
        self.hits += 1
        self.dirty = True
        if self.hits % self.stride == 0:
            self.points.append([round(ts, 3), round(cx, 4), round(cy, 4)])
            if len(self.points) > MAX_TRAJECTORY_POINTS:  # keep memory and DB rows bounded
                self.points = self.points[::2]
                self.stride *= 2


class HistoryBook:
    """Remembers every track of one session so trajectories can be stored."""

    def __init__(self, source_id: str) -> None:
        self.source_id = source_id
        self.tracks: dict[int, TrackHistory] = {}

    def update(self, ts: float, objects: list[TrackedObject]) -> None:
        for o in objects:
            h = self.tracks.get(o.track_id)
            if h is None:
                h = self.tracks[o.track_id] = TrackHistory(o.track_id, self.source_id, o.class_name, ts, ts)
            cx, cy = (o.box[0] + o.box[2]) / 2, (o.box[1] + o.box[3]) / 2
            h.add(ts, cx, cy, o.class_name)

    def dirty_rows(self, session_id: str) -> list[dict[str, Any]]:
        rows = []
        for h in self.tracks.values():
            if not h.dirty:
                continue
            h.dirty = False
            rows.append(
                {
                    "session_id": session_id,
                    "track_id": h.track_id,
                    "source_id": h.source_id,
                    "class_name": h.class_name,
                    "first_seen": datetime.fromtimestamp(h.first_seen, UTC),
                    "last_seen": datetime.fromtimestamp(h.last_seen, UTC),
                    "hits": h.hits,
                    "trajectory": h.points,
                }
            )
        return rows
