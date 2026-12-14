"""Request and response shapes for the API."""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

SourceKind = Literal["browser", "file", "rtsp", "local"]
SessionStatus = Literal["pending", "running", "stopping", "stopped", "completed", "failed"]

_CREDENTIALS = re.compile(r"(//[^:/@\s]+:)[^@\s]*@")


def mask_uri(uri: str | None) -> str | None:
    """Hide the password inside rtsp://user:password@host/... when sending to the browser."""
    return _CREDENTIALS.sub(r"\1***@", uri) if uri else uri


class SourceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    kind: Literal["browser", "rtsp", "local"]
    uri: str | None = Field(default=None, max_length=500)


class SourceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    name: str
    kind: SourceKind
    uri: str | None = None
    original_filename: str | None = None
    location: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    created_at: datetime
    active_session_id: uuid.UUID | None = None
    active_session_status: SessionStatus | None = None


class SourceSettingsUpdate(BaseModel):
    location: str | None = Field(default=None, max_length=160)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)

    @model_validator(mode="after")
    def coordinates_are_paired(self) -> SourceSettingsUpdate:
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Latitude and longitude must be supplied or cleared together")
        return self


class ZoneCreate(BaseModel):
    source_id: uuid.UUID
    name: str = Field(min_length=1, max_length=120)
    shape: Literal["polygon", "line"]
    rule: Literal["count", "restricted", "loitering"] = "count"
    points: list[tuple[float, float]] = Field(min_length=2, max_length=100)
    direction: Literal["both", "a_to_b", "b_to_a"] = "both"
    dwell_seconds: int = Field(default=30, ge=1, le=86400)

    @model_validator(mode="after")
    def validate_shape(self) -> ZoneCreate:
        expected = 2 if self.shape == "line" else None
        if expected and len(self.points) != expected:
            raise ValueError("A line requires exactly two points")
        if self.shape == "polygon" and len(self.points) < 3:
            raise ValueError("A polygon requires at least three points")
        if any(not (0 <= x <= 1 and 0 <= y <= 1) for x, y in self.points):
            raise ValueError("Zone coordinates must be normalized from 0 to 1")
        if self.shape == "line" and self.rule != "count":
            raise ValueError("Line rules only support directional counting")
        return self


class SessionCreate(BaseModel):
    source_id: uuid.UUID
    conf_threshold: float | None = Field(default=None, ge=0.05, le=0.95)
    record_video: bool = False


class SessionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    source_id: uuid.UUID
    status: SessionStatus
    model_name: str
    conf_threshold: float
    record_video: bool
    worker_id: str | None = None
    frame_width: int | None = None
    frame_height: int | None = None
    frames_processed: int
    restarts: int
    error: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    ended_at: datetime | None = None


class TrackOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    session_id: uuid.UUID
    track_id: int
    class_name: str
    first_seen: datetime
    last_seen: datetime
    hits: int
    trajectory: list[Any]
