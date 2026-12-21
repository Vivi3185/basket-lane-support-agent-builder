"""Environment-driven SQLAlchemy engine construction with validated pooling."""

from __future__ import annotations

import os
from dataclasses import dataclass

from sqlalchemy import Engine, create_engine
from sqlalchemy.engine import make_url


@dataclass(frozen=True)
class DatabaseSettings:
    database_url: str
    pool_size: int = 5
    max_overflow: int = 10
    pool_timeout_seconds: int = 30
    pool_recycle_seconds: int = 1800
    pool_pre_ping: bool = True

    def __post_init__(self) -> None:
        url = make_url(self.database_url)
        if url.drivername not in {"postgresql+psycopg", "sqlite"}:
            raise ValueError("DATABASE_URL must use PostgreSQL/psycopg or SQLite")
        for name in ("pool_size", "pool_timeout_seconds", "pool_recycle_seconds"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"{name} must be a positive integer")
        if isinstance(self.max_overflow, bool) or not isinstance(self.max_overflow, int) or self.max_overflow < 0:
            raise ValueError("max_overflow must be a non-negative integer")
        if not isinstance(self.pool_pre_ping, bool):
            raise ValueError("pool_pre_ping must be Boolean")

    @classmethod
    def from_env(cls, environ: dict[str, str] | None = None) -> "DatabaseSettings":
        env = os.environ if environ is None else environ
        database_url = env.get("DATABASE_URL")
        if not database_url:
            raise ValueError("DATABASE_URL is required")
        raw_pre_ping = env.get("DB_POOL_PRE_PING", "true").lower()
        if raw_pre_ping not in {"true", "false"}:
            raise ValueError("DB_POOL_PRE_PING must be true or false")
        return cls(
            database_url=database_url,
            pool_size=int(env.get("DB_POOL_SIZE", "5")),
            max_overflow=int(env.get("DB_MAX_OVERFLOW", "10")),
            pool_timeout_seconds=int(env.get("DB_POOL_TIMEOUT_SECONDS", "30")),
            pool_recycle_seconds=int(env.get("DB_POOL_RECYCLE_SECONDS", "1800")),
            pool_pre_ping=raw_pre_ping == "true",
        )


def create_database_engine(settings: DatabaseSettings) -> Engine:
    """Create an engine without connecting; caller owns and disposes its lifecycle."""

    url = make_url(settings.database_url)
    if url.drivername == "sqlite":
        return create_engine(settings.database_url, pool_pre_ping=settings.pool_pre_ping)
    return create_engine(
        settings.database_url,
        pool_size=settings.pool_size,
        max_overflow=settings.max_overflow,
        pool_timeout=settings.pool_timeout_seconds,
        pool_recycle=settings.pool_recycle_seconds,
        pool_pre_ping=settings.pool_pre_ping,
    )
