from typing import Any

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.config import settings

engine = create_engine(
    settings.sqlalchemy_database_url,
    pool_size=settings.db_pool_min_size,
    max_overflow=max(1, settings.db_pool_max_size - settings.db_pool_min_size),
    pool_pre_ping=True,
    pool_recycle=300,
    future=True,
)

SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
    expire_on_commit=False,
)


def check_db_health() -> dict[str, Any]:
    """Query the connected CockroachDB node via HAProxy to verify cluster connectivity."""
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT crdb_internal.node_id() AS node_id, version() AS version")
        ).one()
        return {"node_id": int(row.node_id), "version": str(row.version)}
