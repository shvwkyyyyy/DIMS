from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID

import bcrypt
import jwt
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import Branch, User
from app.db.transactions import _extract_sqlstate, run_transaction
from app.domain.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    UnauthorizedError,
)
from app.domain.schemas import TokenResponse, UserCreate, UserOut


@dataclass(frozen=True)
class CurrentUser:
    id: UUID
    username: str
    role: str
    branch_id: UUID | None


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))


def create_access_token(user: User) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user.id),
        "username": user.username,
        "role": user.role,
        "branch_id": str(user.branch_id) if user.branch_id else None,
        "iat": now,
        "exp": now + timedelta(minutes=settings.jwt_expire_minutes),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> CurrentUser:
    try:
        payload = jwt.decode(
            token, settings.jwt_secret, algorithms=[settings.jwt_algorithm]
        )
        branch_raw = payload.get("branch_id")
        return CurrentUser(
            id=UUID(payload["sub"]),
            username=payload["username"],
            role=payload["role"],
            branch_id=UUID(branch_raw) if branch_raw else None,
        )
    except (jwt.PyJWTError, KeyError, ValueError) as exc:
        raise UnauthorizedError("Invalid or expired authentication token.") from exc


def assert_branch_access(actor: CurrentUser, branch_id: UUID) -> None:
    if actor.role == "ADMIN":
        return
    if actor.branch_id != branch_id:
        raise ForbiddenError("You do not have access to this branch.")


def seed_admin(username: str, email: str, password: str, full_name: str) -> UserOut:
    """Idempotently ensure an initial ADMIN user exists (CLI-only bootstrap)."""

    def _op(session: Session) -> UserOut:
        existing = session.scalar(select(User).where(User.username == username))
        if existing is not None:
            return UserOut.model_validate(existing)

        admin = User(
            username=username,
            email=email,
            password_hash=hash_password(password),
            full_name=full_name,
            role="ADMIN",
            branch_id=None,
            is_active=True,
        )
        session.add(admin)
        session.flush()
        session.refresh(admin)
        return UserOut.model_validate(admin)

    return run_transaction(_op, idempotent=True)


def authenticate_user(username: str, password: str) -> TokenResponse:
    def _op(session: Session) -> TokenResponse:
        user = session.scalar(select(User).where(User.username == username))
        if user is None or not verify_password(password, user.password_hash):
            raise UnauthorizedError("Invalid username or password.")
        if not user.is_active:
            raise ForbiddenError("User account is deactivated.")
        token = create_access_token(user)
        return TokenResponse(access_token=token, user=UserOut.model_validate(user))

    return run_transaction(_op, idempotent=True)


def create_user(data: UserCreate, actor: CurrentUser) -> UserOut:
    if actor.role != "ADMIN":
        raise ForbiddenError("Only ADMIN users can create accounts.")

    def _op(session: Session) -> UserOut:
        if data.branch_id is not None and session.get(Branch, data.branch_id) is None:
            raise NotFoundError(f"Branch '{data.branch_id}' not found.")

        user = User(
            username=data.username,
            email=data.email,
            password_hash=hash_password(data.password),
            full_name=data.full_name,
            role=data.role,
            branch_id=data.branch_id,
            is_active=True,
        )
        session.add(user)
        try:
            session.flush()
        except IntegrityError as exc:
            if _extract_sqlstate(exc) == "23505":
                raise ConflictError("Username or email already exists.") from exc
            raise
        session.refresh(user)
        return UserOut.model_validate(user)

    return run_transaction(_op, idempotent=False)


def get_user_by_id(user_id: UUID) -> UserOut:
    def _op(session: Session) -> UserOut:
        user = session.get(User, user_id)
        if user is None:
            raise NotFoundError(f"User '{user_id}' not found.")
        return UserOut.model_validate(user)

    return run_transaction(_op, idempotent=True)
