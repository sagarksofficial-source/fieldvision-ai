"""In-memory normalized-coordinate zone and line-crossing evaluation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.workers.tracking import TrackedObject


@dataclass
class TrackZoneState:
    inside_since: float
    loitering_emitted: bool = False


def point_in_polygon(point: tuple[float, float], polygon: list[list[float]]) -> bool:
    x, y = point
    inside = False
    j = len(polygon) - 1
    for i, (xi, yi) in enumerate(polygon):
        xj, yj = polygon[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-12) + xi:
            inside = not inside
        j = i
    return inside


def _orientation(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float]) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _segments_intersect(
    a: tuple[float, float], b: tuple[float, float], c: tuple[float, float], d: tuple[float, float]
) -> bool:
    o1, o2 = _orientation(a, b, c), _orientation(a, b, d)
    o3, o4 = _orientation(c, d, a), _orientation(c, d, b)
    if o1 * o2 < 0 and o3 * o4 < 0:
        return True
    epsilon = 1e-9

    def on_segment(start: tuple[float, float], point: tuple[float, float], end: tuple[float, float]) -> bool:
        return (
            min(start[0], end[0]) - epsilon <= point[0] <= max(start[0], end[0]) + epsilon
            and min(start[1], end[1]) - epsilon <= point[1] <= max(start[1], end[1]) + epsilon
        )

    return (
        (abs(o1) <= epsilon and on_segment(a, c, b))
        or (abs(o2) <= epsilon and on_segment(a, d, b))
        or (abs(o3) <= epsilon and on_segment(c, a, d))
        or (abs(o4) <= epsilon and on_segment(c, b, d))
    )


class ZoneMonitor:
    """Evaluates configured zones against tracker centroids; it never stores source images."""

    def __init__(self, zones: list[dict[str, Any]]) -> None:
        self.zones = zones
        self.previous: dict[int, tuple[float, float]] = {}
        self.inside: dict[tuple[str, int], TrackZoneState] = {}

    def update(self, ts: float, objects: list[TrackedObject]) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        current: dict[int, tuple[float, float]] = {
            obj.track_id: ((obj.box[0] + obj.box[2]) / 2, (obj.box[1] + obj.box[3]) / 2) for obj in objects
        }
        by_id = {obj.track_id: obj for obj in objects}
        for zone in self.zones:
            zone_id = str(zone["id"])
            points = zone["points"]
            if zone["shape"] == "line":
                events.extend(self._line_events(ts, zone, zone_id, points, current, by_id))
                continue

            for track_id, point in current.items():
                key = (zone_id, track_id)
                was_inside = key in self.inside
                is_inside = point_in_polygon(point, points)
                obj = by_id[track_id]
                if is_inside and not was_inside:
                    self.inside[key] = TrackZoneState(ts)
                    events.append(self._event(zone, track_id, "entry", obj.class_name, ts))
                    if zone["rule"] == "restricted":
                        events.append(self._event(zone, track_id, "intrusion", obj.class_name, ts))
                elif is_inside and was_inside:
                    state = self.inside[key]
                    duration = ts - state.inside_since
                    if (
                        zone["rule"] == "loitering"
                        and not state.loitering_emitted
                        and duration >= zone["dwell_seconds"]
                    ):
                        state.loitering_emitted = True
                        events.append(
                            self._event(zone, track_id, "loitering", obj.class_name, ts, dwell_seconds=duration)
                        )
                elif was_inside:
                    state = self.inside.pop(key)
                    events.append(
                        self._event(zone, track_id, "exit", obj.class_name, ts, dwell_seconds=ts - state.inside_since)
                    )
        self.previous = current
        return events

    def _line_events(
        self,
        ts: float,
        zone: dict[str, Any],
        zone_id: str,
        points: list[list[float]],
        current: dict[int, tuple[float, float]],
        by_id: dict[int, TrackedObject],
    ) -> list[dict[str, Any]]:
        a, b = (tuple(points[0]), tuple(points[1]))
        out = []
        for track_id, point in current.items():
            previous = self.previous.get(track_id)
            if previous is None or not _segments_intersect(previous, point, a, b):
                continue
            direction = "a_to_b" if _orientation(a, b, previous) <= 0 < _orientation(a, b, point) else "b_to_a"
            if zone["direction"] not in ("both", direction):
                continue
            out.append(
                self._event(zone, track_id, "line_crossing", by_id[track_id].class_name, ts, direction=direction)
            )
        return out

    @staticmethod
    def _event(
        zone: dict[str, Any], track_id: int, kind: str, class_name: str, ts: float, **details: Any
    ) -> dict[str, Any]:
        return {
            "zone_id": zone["id"],
            "track_id": track_id,
            "kind": kind,
            "occurred_at": datetime.fromtimestamp(ts, UTC),
            "details": {"zone_name": zone["name"], "class_name": class_name, **details},
        }
