import hashlib
import json
import logging
import random
import time
from typing import Any, Callable, TypeVar

from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import IdempotencyKey
from app.db.pool import SessionLocal
from app.domain.exceptions import (
    IdempotencyConflictError,
    TransactionRetryExhaustedError,
)

logger = logging.getLogger("dims.transactions")

T = TypeVar("T")

SERIALIZATION_SQLSTATE = "40001"
AMBIGUOUS_OR_CONN_SQLSTATES = {
    "40003",  # StatementCompletionUnknown (ambiguous commit during node failure)
    "08000",  # Connection exception
    "08003",  # Connection does not exist
    "08006",  # Connection failure
    "57P01",  # Admin shutdown
    "57P02",  # Crash shutdown
    "57P03",  # Cannot connect now
}


def _extract_sqlstate(exc: DBAPIError) -> str | None:
    orig = getattr(exc, "orig", None)
    if orig is None:
        return None
    return getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)


def _is_retryable_db_error(
    exc: DBAPIError, *, idempotent: bool
) -> tuple[bool, str]:
    sqlstate = _extract_sqlstate(exc)

    # Branch 1: Serialization conflicts are guaranteed rolled back -> always safe to retry.
    if sqlstate == SERIALIZATION_SQLSTATE:
        return True, "sqlstate=40001"

    # Branch 2: DB replied with an explicit SQLSTATE.
    if sqlstate is not None:
        if sqlstate in AMBIGUOUS_OR_CONN_SQLSTATES:
            return idempotent, f"sqlstate={sqlstate}(idempotent={idempotent})"
        # Permanent DB errors (e.g. 28P01 bad auth, 3D000 missing DB, 23514 CHECK) fail immediately.
        return False, f"non_retryable(sqlstate={sqlstate})"

    # Branch 3: No SQLSTATE -> TCP socket dropped / connection invalidated mid-flight.
    if exc.connection_invalidated or isinstance(exc, (OperationalError, InterfaceError)):
        return idempotent, f"connection_lost:{type(exc).__name__}(idempotent={idempotent})"

    return False, "non_retryable(unknown)"


def run_transaction(
    fn: Callable[[Session], T],
    *,
    idempotent: bool = False,
    max_retries: int | None = None,
) -> T:
    """Execute ``fn(session)`` inside a CockroachDB SERIALIZABLE transaction.

    - Always retries SQLSTATE 40001 (serialization conflict, guaranteed rolled back).
    - Retries SQLSTATE 40003 and connection drops ONLY when ``idempotent=True``
      (reads or writes protected by idempotency_keys) to prevent duplicate writes.
    - Fails fast on permanent SQLSTATE errors (e.g., bad credentials or CHECK violations).
    """
    retries = settings.db_max_retries if max_retries is None else max_retries
    base_delay_s = settings.db_retry_base_delay_ms / 1000.0

    for attempt in range(retries + 1):
        try:
            with SessionLocal() as session:
                with session.begin():
                    result = fn(session)
            if attempt > 0:
                logger.info("Transaction succeeded after %d retry attempt(s).", attempt)
            return result
        except DBAPIError as exc:
            retryable, reason = _is_retryable_db_error(exc, idempotent=idempotent)
            if not retryable:
                raise
            if attempt >= retries:
                logger.error(
                    "Transaction failed after %d attempts (%s): %s",
                    attempt + 1,
                    reason,
                    exc,
                )
                raise TransactionRetryExhaustedError(
                    f"Database transaction failed after {attempt + 1} attempts ({reason})."
                ) from exc

            delay_s = min(
                2.0, base_delay_s * (2**attempt) + random.uniform(0, base_delay_s)
            )
            logger.warning(
                "Retryable DB error on attempt %d/%d (%s). Retrying in %.3fs...",
                attempt + 1,
                retries + 1,
                reason,
                delay_s,
            )
            time.sleep(delay_s)

    raise TransactionRetryExhaustedError("Transaction retries exhausted.")


def hash_request_payload(payload: dict[str, Any]) -> str:
    """Create a deterministic SHA-256 hash of a request payload."""
    canonical = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def execute_idempotent(
    session: Session,
    idempotency_key: str,
    operation: str,
    payload: dict[str, Any],
    work_fn: Callable[[Session], tuple[int, dict[str, Any]]],
) -> tuple[int, dict[str, Any]]:
    """Run ``work_fn(session)`` once for a given ``idempotency_key`` inside the same transaction."""
    expected_hash = hash_request_payload(payload)
    existing = session.get(IdempotencyKey, idempotency_key)
    if existing is not None:
        if existing.request_hash != expected_hash:
            raise IdempotencyConflictError(
                f"Idempotency-Key '{idempotency_key}' was already used with a different request payload."
            )
        return int(existing.response_status), dict(existing.response_body)

    status_code, body = work_fn(session)
    record = IdempotencyKey(
        key=idempotency_key,
        operation=operation,
        request_hash=expected_hash,
        response_status=status_code,
        response_body=body,
    )
    session.add(record)
    session.flush()
    return status_code, body
