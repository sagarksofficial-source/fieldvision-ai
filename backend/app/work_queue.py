"""Redis-based work queue.

Only very basic Redis commands are used (LPUSH, LTRIM, RPOP, SET NX EX, PUBLISH), so it also works with the
older Redis ports for Windows. Keys:

  fv:jobs              list of start-session jobs (workers pop them)
  fv:frames:<session>  bounded list of camera frames from the browser (old frames are dropped)
  fv:stop:<session>    stop flag
  fv:owner:<session>   which worker owns the session (short lifetime, refreshed while alive)
  fv:live:<session>    pub/sub channel with live results for the browser
"""

from __future__ import annotations

import json
import struct
import time
from typing import Any

import redis

FRAME_HEADER = struct.Struct(">Id")  # frame id (uint32), server receive time (float64)

JOBS_KEY = "fv:jobs"


def frames_key(sid: str) -> str:
    return f"fv:frames:{sid}"


def stop_key(sid: str) -> str:
    return f"fv:stop:{sid}"


def owner_key(sid: str) -> str:
    return f"fv:owner:{sid}"


def live_channel(sid: str) -> str:
    return f"fv:live:{sid}"


def latest_key(sid: str) -> str:
    return f"fv:latest:{sid}"


def dropped_key(sid: str) -> str:
    return f"fv:dropped:{sid}"


def worker_key(wid: str) -> str:
    return f"fv:worker:{wid}"


def ticket_key(ticket: str) -> str:
    return f"fv:ticket:{ticket}"


def pack_frame(frame_id: int, received_at: float, jpeg: bytes) -> bytes:
    return FRAME_HEADER.pack(frame_id & 0xFFFFFFFF, received_at) + jpeg


def unpack_frame(blob: bytes) -> tuple[int, float, bytes]:
    if len(blob) <= FRAME_HEADER.size:
        raise ValueError("frame too short")
    frame_id, received_at = FRAME_HEADER.unpack_from(blob)
    return frame_id, received_at, blob[FRAME_HEADER.size :]


# Atomic "refresh my ownership" script: only extends the lifetime if we are still the owner.
_REFRESH_LUA = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
  return redis.call('EXPIRE', KEYS[1], ARGV[2])
end
return 0
"""


class WorkQueue:
    def __init__(self, client: redis.Redis, max_frames: int = 2, owner_ttl: int = 20) -> None:
        self.r = client
        self.max_frames = max(1, max_frames)
        self.owner_ttl = owner_ttl
        self._refresh = client.register_script(_REFRESH_LUA)
        self._listener_cache: dict[str, tuple[float, bool]] = {}

    # ---- jobs -------------------------------------------------
    def enqueue_start(self, session_id: str) -> None:
        self.r.rpush(JOBS_KEY, json.dumps({"type": "start", "session_id": session_id}))

    def pop_job(self) -> dict[str, Any] | None:
        raw = self.r.lpop(JOBS_KEY)
        if raw is None:
            return None
        data = json.loads(raw)
        return data if isinstance(data, dict) else None

    # ---- frames (backpressure: keep only the newest N) ----------
    def push_frame(self, session_id: str, blob: bytes) -> int:
        """Add a frame; returns how many old frames were dropped because the queue was full."""
        pipe = self.r.pipeline(transaction=False)
        pipe.lpush(frames_key(session_id), blob)
        pipe.ltrim(frames_key(session_id), 0, self.max_frames - 1)
        pipe.expire(frames_key(session_id), 120)
        length = int(pipe.execute()[0])
        dropped = max(0, length - self.max_frames)
        if dropped:
            self.r.incrby(dropped_key(session_id), dropped)
        return dropped

    def pop_frame(self, session_id: str) -> bytes | None:
        value = self.r.rpop(frames_key(session_id))
        return value if isinstance(value, bytes) else None

    def dropped_total(self, session_id: str) -> int:
        value = self.r.get(dropped_key(session_id))
        return int(value) if value else 0

    # ---- ownership and stop flag ---------------------------------
    def claim(self, session_id: str, worker_id: str) -> bool:
        return bool(self.r.set(owner_key(session_id), worker_id, nx=True, ex=self.owner_ttl))

    def refresh_owner(self, session_id: str, worker_id: str) -> bool:
        return bool(self._refresh(keys=[owner_key(session_id)], args=[worker_id, self.owner_ttl]))

    def release(self, session_id: str, worker_id: str) -> None:
        if self.owner(session_id) == worker_id:
            self.r.delete(owner_key(session_id))

    def owner(self, session_id: str) -> str | None:
        value = self.r.get(owner_key(session_id))
        return value.decode() if isinstance(value, bytes) else None

    def request_stop(self, session_id: str) -> None:
        self.r.set(stop_key(session_id), "1", ex=3600)

    def stop_requested(self, session_id: str) -> bool:
        return bool(self.r.exists(stop_key(session_id)))

    def clear_session(self, session_id: str) -> None:
        self.r.delete(frames_key(session_id), stop_key(session_id), dropped_key(session_id))

    # ---- live results ----------------------------------------------
    def publish(self, session_id: str, message: str) -> None:
        self.r.publish(live_channel(session_id), message)
        self.r.set(latest_key(session_id), message, ex=15)

    def has_listeners(self, session_id: str) -> bool:
        """Cached for one second so we skip expensive preview encoding when nobody watches."""
        now = time.monotonic()
        cached = self._listener_cache.get(session_id)
        if cached and now - cached[0] < 1.0:
            return cached[1]
        counts = self.r.pubsub_numsub(live_channel(session_id))
        value = bool(counts and counts[0][1] > 0)
        self._listener_cache[session_id] = (now, value)
        return value

    # ---- worker heartbeats -----------------------------------------
    def heartbeat(self, worker_id: str, payload: dict[str, Any], ttl: int = 15) -> None:
        self.r.set(worker_key(worker_id), json.dumps(payload), ex=ttl)

    def workers(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for key in self.r.scan_iter(match="fv:worker:*", count=100):
            raw = self.r.get(key)
            if raw:
                out.append(json.loads(raw))
        return sorted(out, key=lambda w: str(w.get("worker_id", "")))
