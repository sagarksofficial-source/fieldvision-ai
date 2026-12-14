"""WebSockets: /ws/ingest (browser camera frames in) and /ws/live (results out).

The API never decodes or analyses a frame. It only checks the size and the JPEG marker and hands the bytes to Redis.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
import uuid
from datetime import UTC, datetime
from typing import Any, cast

import redis.asyncio as aioredis
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import select

from app.config import get_settings
from app.db.models import AuthSession, CaptureSession, Source
from app.db.session import get_sessionmaker
from app.security import TICKET_TTL_SECONDS, token_digest
from app.work_queue import WorkQueue, latest_key, live_channel, pack_frame, ticket_key

router = APIRouter(tags=["live"])


def async_redis() -> aioredis.Redis:
    """A new client each time: it is cheap, and it stays safe across event loops."""
    return aioredis.Redis.from_url(get_settings().redis_url)


async def _authorized(ws: WebSocket) -> bool:
    """Browsers cannot set headers on WebSockets, so a short one-time ticket is used instead of the token."""
    ticket = ws.query_params.get("ticket")
    if ticket:
        client = async_redis()
        try:
            pipe = client.pipeline(transaction=True)
            pipe.get(ticket_key(ticket))
            pipe.delete(ticket_key(ticket))
            value, _ = await pipe.execute()
        finally:
            await cast(Any, client).aclose()
        return value is not None
    token = ws.headers.get("authorization", "")
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    else:
        token = ws.headers.get("x-api-token", "")
    if not token:
        return False
    with get_sessionmaker()() as db:
        return (
            db.scalar(
                select(AuthSession.id).where(
                    AuthSession.token_hash == token_digest(token), AuthSession.expires_at > datetime.now(UTC)
                )
            )
            is not None
        )


def _load_session(session_id: str) -> tuple[CaptureSession, Source] | None:
    try:
        sid = uuid.UUID(session_id)
    except ValueError:
        return None
    with get_sessionmaker()() as db:
        sess = db.get(CaptureSession, sid)
        if sess is None:
            return None
        src = db.get(Source, sess.source_id)
        if src is None:
            return None
        db.expunge_all()
        return sess, src


@router.websocket("/ws/ingest/{session_id}")
async def ingest(ws: WebSocket, session_id: str) -> None:
    if not await _authorized(ws):
        await ws.close(code=4401)
        return
    loaded = await asyncio.to_thread(_load_session, session_id)
    if loaded is None or loaded[1].kind != "browser" or loaded[0].status not in ("pending", "running"):
        await ws.close(code=4404)
        return
    settings = ws.app.state.settings
    queue_client = _sync_queue()
    await ws.accept()
    try:
        while True:
            data = await ws.receive_bytes()
            if len(data) > settings.max_frame_bytes or len(data) < 8:
                await ws.close(code=1009)
                return
            frame_id = int.from_bytes(data[:4], "big")
            jpeg = data[4:]
            if jpeg[:2] != b"\xff\xd8":  # not a JPEG: ignore silently
                continue
            await asyncio.to_thread(queue_client.push_frame, session_id, pack_frame(frame_id, time.time(), jpeg))
    except WebSocketDisconnect:
        return
    except RuntimeError:
        return


_queue: WorkQueue | None = None


def _sync_queue() -> WorkQueue:
    global _queue
    if _queue is None:
        from app.api.deps import get_redis

        s = get_settings()
        _queue = WorkQueue(get_redis(), max_frames=s.queue_max_frames, owner_ttl=s.owner_ttl_seconds)
    return _queue


@router.websocket("/ws/live/{session_id}")
async def live(ws: WebSocket, session_id: str) -> None:
    if not await _authorized(ws):
        await ws.close(code=4401)
        return
    try:
        uuid.UUID(session_id)
    except ValueError:
        await ws.close(code=4404)
        return
    await ws.accept()
    client = async_redis()
    pubsub = client.pubsub()
    await pubsub.subscribe(live_channel(session_id))
    try:
        latest = await client.get(latest_key(session_id))
        if latest:
            await ws.send_text(latest.decode())
        sender = asyncio.create_task(_forward(ws, pubsub))
        receiver = asyncio.create_task(_drain(ws))  # notices when the browser disconnects
        done, pending = await asyncio.wait({sender, receiver}, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        for task in done:
            with contextlib.suppress(Exception):
                task.result()
    finally:
        with contextlib.suppress(Exception):
            await pubsub.unsubscribe(live_channel(session_id))
            await cast(Any, pubsub).aclose()
            await cast(Any, client).aclose()


async def _forward(ws: WebSocket, pubsub: aioredis.client.PubSub) -> None:
    while True:
        message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
        if message and message.get("type") == "message":
            data = message["data"]
            await ws.send_text(data.decode() if isinstance(data, bytes) else str(data))


async def _drain(ws: WebSocket) -> None:
    with contextlib.suppress(WebSocketDisconnect):
        while True:
            await ws.receive_text()


__all__ = ["TICKET_TTL_SECONDS", "router"]
