"""Password hashing, account sessions, WebSocket tickets, and a simple rate limiter."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from collections import defaultdict, deque
from datetime import UTC, datetime, timedelta

import redis
from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import AuthSession, User
from app.db.session import get_db
from app.work_queue import ticket_key

TICKET_TTL_SECONDS = 30


PASSWORD_SCRYPT_N = 2**14
PASSWORD_SCRYPT_R = 8
PASSWORD_SCRYPT_P = 1
AUTH_SESSION_HOURS = 12


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(
        password.encode(), salt=salt, n=PASSWORD_SCRYPT_N, r=PASSWORD_SCRYPT_R, p=PASSWORD_SCRYPT_P, dklen=64
    )
    return f"scrypt${PASSWORD_SCRYPT_N}${PASSWORD_SCRYPT_R}${PASSWORD_SCRYPT_P}${salt.hex()}${derived.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, n, r, p, salt_hex, expected_hex = encoded.split("$")
        if algorithm != "scrypt":
            return False
        actual = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), n=int(n), r=int(r), p=int(p), dklen=64)
        return hmac.compare_digest(actual.hex(), expected_hex)
    except (ValueError, TypeError):
        return False


def extract_token(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return request.headers.get("x-api-token")


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_session(db: Session, user: User) -> tuple[str, datetime]:
    token = secrets.token_urlsafe(36)
    expires = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=AUTH_SESSION_HOURS)
    db.add(AuthSession(token_hash=token_digest(token), user_id=user.id, expires_at=expires))
    db.commit()
    return token, expires


def require_user(request: Request, db: Session = Depends(get_db)) -> User:
    token = extract_token(request)
    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in to continue")
    session = db.scalar(
        select(AuthSession).where(
            AuthSession.token_hash == token_digest(token), AuthSession.expires_at > datetime.now(UTC)
        )
    )
    user = db.get(User, session.user_id) if session else None
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Session expired. Sign in again.")
    request.state.user = user
    return user


def require_admin(user: User = Depends(require_user)) -> User:
    if user.role != "admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Administrator access required")
    return user


def issue_ticket(client: redis.Redis) -> str:
    ticket = secrets.token_urlsafe(24)
    client.set(ticket_key(ticket), "1", ex=TICKET_TTL_SECONDS)
    return ticket


def consume_ticket(client: redis.Redis, ticket: str | None) -> bool:
    """One-time use. MULTI/EXEC keeps it atomic without needing GETDEL (Redis 6.2+)."""
    if not ticket:
        return False
    pipe = client.pipeline(transaction=True)
    pipe.get(ticket_key(ticket))
    pipe.delete(ticket_key(ticket))
    value, _ = pipe.execute()
    return value is not None


class RateLimiter:
    """Sliding window per key, kept in memory (fine for one API process)."""

    def __init__(self, limit_per_minute: int) -> None:
        self.limit = limit_per_minute
        self.hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str, now: float | None = None) -> bool:
        if self.limit <= 0:
            return True
        now = time.monotonic() if now is None else now
        window = self.hits[key]
        while window and now - window[0] > 60:
            window.popleft()
        if len(window) >= self.limit:
            return False
        window.append(now)
        if len(self.hits) > 10_000:  # keep memory bounded
            for k in [k for k, v in self.hits.items() if not v][:1000]:
                del self.hits[k]
        return True


def client_address(request: Request, trust_proxy: bool) -> str:
    if trust_proxy:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"
