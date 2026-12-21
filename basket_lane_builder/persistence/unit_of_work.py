"""Context-local SQLAlchemy unit of work shared by durable repositories.

Repository methods called inside this boundary flush but do not commit. Exiting
normally commits once; any exception rolls back every change in the session.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass

from sqlalchemy.orm import Session, sessionmaker


@dataclass(frozen=True)
class _ActiveTransaction:
    factory: sessionmaker[Session]
    session: Session


_active: ContextVar[_ActiveTransaction | None] = ContextVar("basket_lane_db_uow", default=None)


class SqlAlchemyUnitOfWork:
    """One explicit transaction, safe to use concurrently across request contexts."""

    def __init__(self, factory: sessionmaker[Session]) -> None:
        self._factory = factory
        self._session: Session | None = None
        self._token: Token | None = None

    def __enter__(self) -> "SqlAlchemyUnitOfWork":
        if _active.get() is not None:
            raise RuntimeError("nested persistence unit of work is not supported")
        self._session = self._factory()
        try:
            self._session.begin()
        except Exception:
            self._session.close()
            self._session = None
            raise
        self._token = _active.set(_ActiveTransaction(self._factory, self._session))
        return self

    def __exit__(self, exc_type, exc, traceback) -> bool:
        assert self._session is not None and self._token is not None
        try:
            if exc_type is None:
                self._session.commit()
            else:
                self._session.rollback()
        except Exception:
            self._session.rollback()
            raise
        finally:
            self._active_reset()
            self._session.close()
        return False

    def _active_reset(self) -> None:
        assert self._token is not None
        _active.reset(self._token)


@contextmanager
def repository_session(factory: sessionmaker[Session]) -> Iterator[tuple[Session, bool]]:
    """Yield the shared session and whether an outer UOW owns its commit."""

    active = _active.get()
    if active is not None:
        if active.factory is not factory:
            raise RuntimeError("repositories in a unit of work must share one session factory")
        yield active.session, True
        return
    session = factory()
    try:
        with session.begin():
            yield session, False
    finally:
        session.close()


def transaction_is_active(factory: sessionmaker[Session] | None = None) -> bool:
    active = _active.get()
    return active is not None and (factory is None or active.factory is factory)
