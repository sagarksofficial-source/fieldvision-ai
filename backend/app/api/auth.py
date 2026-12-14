"""Username/password sign-in, one-time administrator setup, and account management."""

from __future__ import annotations

import re
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit import record_audit
from app.db.models import AuthSession, User
from app.db.session import get_db
from app.security import (
    extract_token,
    hash_password,
    issue_session,
    require_admin,
    require_user,
    token_digest,
    verify_password,
)

router = APIRouter(tags=["authentication"])
USERNAME = re.compile(r"^[A-Za-z0-9_.-]{3,64}$")


class Credentials(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=12, max_length=256)


class UserCreate(Credentials):
    role: Literal["admin", "user"] = "user"


class UserUpdate(BaseModel):
    role: Literal["admin", "user"] | None = None
    password: str | None = Field(default=None, min_length=12, max_length=256)


def _validate_username(username: str) -> str:
    value = username.strip().lower()
    if not USERNAME.fullmatch(value):
        raise HTTPException(422, "Username must be 3–64 characters: letters, numbers, dot, underscore, or hyphen")
    return value


def _user_out(user: User) -> dict[str, object]:
    return {"id": str(user.id), "username": user.username, "role": user.role, "created_at": user.created_at}


@router.get("/api/auth/status")
def auth_status(db: Session = Depends(get_db)) -> dict[str, bool]:
    return {"setup_required": db.scalar(select(func.count()).select_from(User)) == 0}


@router.post("/api/auth/bootstrap", status_code=status.HTTP_201_CREATED)
def bootstrap_admin(body: Credentials, db: Session = Depends(get_db)) -> dict[str, object]:
    # Serialize first-admin setup across concurrent requests; only the winner can create the initial account.
    db.execute(text("SELECT pg_advisory_xact_lock(727002)"))
    if db.scalar(select(func.count()).select_from(User)):
        db.rollback()
        raise HTTPException(409, "Administrator setup has already been completed")
    user = User(username=_validate_username(body.username), password_hash=hash_password(body.password), role="admin")
    db.add(user)
    db.flush()
    record_audit(db, user, "bootstrap", "account", str(user.id), {"role": "admin"})
    token, expires = issue_session(db, user)
    return {"token": token, "expires_at": expires, "user": _user_out(user)}


@router.post("/api/auth/login")
def login(body: Credentials, db: Session = Depends(get_db)) -> dict[str, object]:
    username = body.username.strip().lower()
    user = db.scalar(select(User).where(User.username == username))
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(401, "Incorrect username or password")
    record_audit(db, user, "login", "account", str(user.id))
    token, expires = issue_session(db, user)
    return {"token": token, "expires_at": expires, "user": _user_out(user)}


@router.get("/api/auth/me")
def me(user: User = Depends(require_user)) -> dict[str, object]:
    return _user_out(user)


@router.post("/api/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)) -> None:
    token = extract_token(request)
    if token:
        db.query(AuthSession).filter(AuthSession.token_hash == token_digest(token)).delete()
        record_audit(db, user, "logout", "account", str(user.id))
        db.commit()


@router.get("/api/admin/users")
def list_users(_: User = Depends(require_admin), db: Session = Depends(get_db)) -> list[dict[str, object]]:
    return [_user_out(user) for user in db.scalars(select(User).order_by(User.created_at, User.username))]


@router.post("/api/admin/users", status_code=status.HTTP_201_CREATED)
def create_user(body: UserCreate, _: User = Depends(require_admin), db: Session = Depends(get_db)) -> dict[str, object]:
    user = User(username=_validate_username(body.username), password_hash=hash_password(body.password), role=body.role)
    db.add(user)
    db.flush()
    record_audit(db, _, "create", "account", str(user.id), {"username": user.username, "role": user.role})
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "That username is already in use") from None
    db.refresh(user)
    return _user_out(user)


@router.patch("/api/admin/users/{user_id}")
def update_user(
    user_id: uuid.UUID,
    body: UserUpdate,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(404, "User not found")
    if body.role == "user" and user.role == "admin":
        admins = db.scalar(select(func.count()).select_from(User).where(User.role == "admin")) or 0
        if admins <= 1:
            raise HTTPException(409, "The last administrator cannot be demoted")
    if user.id == admin.id and body.role == "user":
        raise HTTPException(409, "You cannot demote your own account")
    if body.role is not None:
        user.role = body.role
    if body.password is not None:
        user.password_hash = hash_password(body.password)
        db.execute(text("DELETE FROM auth_sessions WHERE user_id = :uid"), {"uid": user.id})
    record_audit(
        db,
        admin,
        "update",
        "account",
        str(user.id),
        {"username": user.username, "role": body.role, "password_reset": body.password is not None},
    )
    db.commit()
    db.refresh(user)
    return _user_out(user)


@router.delete("/api/admin/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_user(user_id: uuid.UUID, admin: User = Depends(require_admin), db: Session = Depends(get_db)) -> None:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(404, "User not found")
    if user.id == admin.id:
        raise HTTPException(409, "You cannot delete your own account")
    if user.role == "admin":
        admins = db.scalar(select(func.count()).select_from(User).where(User.role == "admin")) or 0
        if admins <= 1:
            raise HTTPException(409, "The last administrator cannot be deleted")
    db.delete(user)
    record_audit(db, admin, "delete", "account", str(user.id), {"username": user.username, "role": user.role})
    db.commit()
