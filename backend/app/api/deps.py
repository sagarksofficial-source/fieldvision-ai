"""Shared FastAPI dependencies."""

from __future__ import annotations

from collections.abc import Iterator
from functools import lru_cache

import redis

from app.config import get_settings
from app.work_queue import WorkQueue


@lru_cache
def _redis_client() -> redis.Redis:
    return redis.Redis.from_url(get_settings().redis_url, socket_connect_timeout=3, socket_timeout=5)


def get_redis() -> redis.Redis:
    return _redis_client()


def get_queue() -> Iterator[WorkQueue]:
    s = get_settings()
    yield WorkQueue(get_redis(), max_frames=s.queue_max_frames, owner_ttl=s.owner_ttl_seconds)
