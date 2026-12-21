"""SQLAlchemy declarative base shared by persistence models and Alembic."""

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Root metadata for the Stage 6.3 relational schema."""

