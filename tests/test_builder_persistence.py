"""Stage 6.3 schema and lifecycle tests (SQLite is not PostgreSQL coverage)."""

from __future__ import annotations

from decimal import Decimal
from datetime import datetime, timezone
import os
from pathlib import Path
import uuid

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.autogenerate import compare_metadata
import pytest
from sqlalchemy import create_engine, event, insert, select
from sqlalchemy.exc import IntegrityError

from basket_lane_builder.persistence.base import Base
from basket_lane_builder.persistence.engine import DatabaseSettings, create_database_engine
from basket_lane_builder.persistence.models import (
    ApprovalRecordRow, AuditEventRow, Conversation, IdempotencyRecord, IdentityRef,
    OutboxEvent, RefundIntakeKey, RefundRequestRow, Tenant,
)
from basket_lane_builder.persistence.session import create_session_factory, session_scope


ROOT = Path(__file__).resolve().parents[1]


def sqlite_engine(path: str = ":memory:"):
    engine = create_engine(f"sqlite:///{path}" if path != ":memory:" else "sqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def _foreign_keys(dbapi_connection, _record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    return engine


def seed_tenant_identity(session):
    tenant = Tenant(tenant_key="tenant-one")
    session.add(tenant)
    session.flush()
    identity = IdentityRef(tenant_id=tenant.id, issuer="host", subject_ref=b"opaque-subject-digest")
    session.add(identity)
    session.flush()
    return tenant, identity


def seed_refund(session, tenant, identity, request_id="approval-1"):
    row = RefundRequestRow(
        tenant_id=tenant.id, identity_ref_id=identity.id, request_id=request_id,
        order_ref=b"opaque-order", amount=Decimal("50.00"), amount_text="50.00", currency="INR",
        reason_ciphertext=b"ciphertext", request_digest="a" * 64,
    )
    session.add(row)
    session.flush()
    return row


def test_metadata_has_all_expected_tables_and_exact_money_type():
    assert set(Base.metadata.tables) == {
        "tenants", "identity_refs", "conversations", "refund_requests", "approval_records",
        "audit_events", "idempotency_records", "refund_intake_keys", "outbox_events",
    }
    amount = Base.metadata.tables["refund_requests"].c.amount.type
    assert amount.asdecimal is True
    assert (amount.precision, amount.scale) == (38, 18)
    assert "conversation_messages" not in Base.metadata.tables
    for table in Base.metadata.tables.values():
        for column in table.columns:
            if column.name.endswith("_at"):
                assert getattr(column.type, "timezone", False), f"{table.name}.{column.name} must be timezone-aware"


def test_foreign_keys_and_tenant_scoped_relationships_are_declared():
    assert {(fk.parent.name, fk.target_fullname) for fk in Conversation.__table__.foreign_keys} == {
        ("tenant_id", "identity_refs.tenant_id"), ("identity_ref_id", "identity_refs.id")
    }
    assert any(fk.target_fullname == "refund_requests.tenant_id" for fk in ApprovalRecordRow.__table__.foreign_keys)
    assert any(fk.target_fullname == "refund_requests.request_id" for fk in RefundIntakeKey.__table__.foreign_keys)
    assert any(fk.target_fullname == "tenants.id" for fk in AuditEventRow.__table__.foreign_keys)


def test_sqlite_enforces_foreign_keys_and_cross_tenant_identity_binding():
    engine = sqlite_engine()
    Base.metadata.create_all(engine)
    factory = create_session_factory(engine)
    with pytest.raises(IntegrityError):
        with session_scope(factory) as session:
            _tenant_a, identity_a = seed_tenant_identity(session)
            tenant_b, _identity_b = seed_tenant_identity_for(session, "tenant-two")
            session.add(Conversation(
                tenant_id=tenant_b.id, identity_ref_id=identity_a.id, session_ref=b"session-ref",
                state_ciphertext=b"ciphertext", encryption_key_ref="key-ref",
            ))
            session.flush()
    engine.dispose()


def test_tenant_scoped_unique_constraints_allow_same_key_in_other_tenant():
    engine = sqlite_engine()
    Base.metadata.create_all(engine)
    factory = create_session_factory(engine)
    with session_scope(factory) as session:
        t1, i1 = seed_tenant_identity(session)
        t2, i2 = seed_tenant_identity_for(session, "tenant-two")
        seed_refund(session, t1, i1, "same-request")
        seed_refund(session, t2, i2, "same-request")
    with pytest.raises(IntegrityError):
        with session_scope(factory) as session:
            session.add(Tenant(tenant_key="tenant-one"))
    engine.dispose()


def seed_tenant_identity_for(session, tenant_key: str):
    tenant = Tenant(tenant_key=tenant_key)
    session.add(tenant)
    session.flush()
    identity = IdentityRef(tenant_id=tenant.id, issuer="host", subject_ref=tenant_key.encode())
    session.add(identity)
    session.flush()
    return tenant, identity


def test_database_constraints_reject_bad_states_amounts_and_currency():
    engine = sqlite_engine()
    Base.metadata.create_all(engine)
    factory = create_session_factory(engine)
    with session_scope(factory) as session:
        tenant, identity = seed_tenant_identity(session)
        refund = seed_refund(session, tenant, identity)
        approval_values = (tenant.id, refund.request_id)
    with pytest.raises(IntegrityError):
        with session_scope(factory) as session:
            session.add(ApprovalRecordRow(tenant_id=approval_values[0], request_id=approval_values[1], state="imagined", expires_at=datetime(2030, 1, 1, tzinfo=timezone.utc)))
    with session_scope(factory) as session:
        tenant = session.execute(select(Tenant)).scalar_one()
        identity = session.execute(select(IdentityRef)).scalar_one()
        common = {"tenant_id": tenant.id, "identity_ref_id": identity.id, "order_ref": b"order", "reason_ciphertext": b"x", "request_digest": "b" * 64}
    for amount, currency in ((Decimal("0"), "INR"), (Decimal("-0.01"), "INR"), (Decimal("4.00"), "TOOLONG")):
        with pytest.raises(IntegrityError):
            with session_scope(factory) as session:
                session.add(RefundRequestRow(request_id=str(uuid.uuid4()), amount=amount, currency=currency, **common))
    engine.dispose()


def test_idempotency_and_outbox_uniqueness_are_enforced():
    engine = sqlite_engine()
    Base.metadata.create_all(engine)
    factory = create_session_factory(engine)
    with session_scope(factory) as session:
        tenant, _identity = seed_tenant_identity(session)
        session.add(IdempotencyRecord(tenant_id=tenant.id, scope="refund", idempotency_key="r1", payload_digest="a" * 64, state="pending"))
        session.add(OutboxEvent(tenant_id=tenant.id, aggregate_type="refund", aggregate_ref="opaque", event_type="review", dedupe_key="r1", payload_ciphertext=b"x"))
    for model, values in (
        (IdempotencyRecord, {"scope": "refund", "idempotency_key": "r1", "payload_digest": "c" * 64, "state": "unknown"}),
        (OutboxEvent, {"aggregate_type": "refund", "aggregate_ref": "opaque", "event_type": "review", "dedupe_key": "r1", "payload_ciphertext": b"y"}),
    ):
        with pytest.raises(IntegrityError):
            with session_scope(factory) as session:
                tenant = session.execute(select(Tenant)).scalar_one()
                session.add(model(tenant_id=tenant.id, **values))
    engine.dispose()


def test_session_scope_commits_and_rolls_back_and_engine_disposes():
    settings = DatabaseSettings("sqlite:///:memory:")
    engine = create_database_engine(settings)
    Base.metadata.create_all(engine)
    factory = create_session_factory(engine)
    with session_scope(factory) as session:
        session.add(Tenant(tenant_key="committed"))
    with pytest.raises(RuntimeError):
        with session_scope(factory) as session:
            session.add(Tenant(tenant_key="rolled-back"))
            raise RuntimeError("fail transaction")
    with factory() as session:
        assert [t.tenant_key for t in session.scalars(select(Tenant)).all()] == ["committed"]
    engine.dispose()


def test_database_settings_require_url_and_validate_pool_values():
    with pytest.raises(ValueError, match="DATABASE_URL is required"):
        DatabaseSettings.from_env({})
    with pytest.raises(ValueError, match="pool_size"):
        DatabaseSettings("sqlite:///:memory:", pool_size=0)
    with pytest.raises(ValueError, match="DATABASE_URL"):
        DatabaseSettings("mysql://localhost/db")


def test_alembic_upgrade_and_metadata_are_consistent(monkeypatch):
    database_path = ROOT / f".migration-check-{uuid.uuid4().hex}.sqlite"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{database_path.as_posix()}")
    config = Config(str(ROOT / "alembic.ini"))
    try:
        command.upgrade(config, "head")
        engine = create_engine(f"sqlite:///{database_path.as_posix()}")
        with engine.connect() as connection:
            differences = compare_metadata(MigrationContext.configure(connection), Base.metadata)
        assert differences == []
        engine.dispose()
    finally:
        database_path.unlink(missing_ok=True)


def test_stage_64_migrations_backfill_legacy_schema_rows(monkeypatch):
    database_path = ROOT / f".migration-backfill-{uuid.uuid4().hex}.sqlite"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{database_path.as_posix()}")
    config = Config(str(ROOT / "alembic.ini"))
    try:
        command.upgrade(config, "6478f12424e3")
        engine = create_engine(f"sqlite:///{database_path.as_posix()}")
        tenant_id, identity_id, refund_id, audit_id = (uuid.uuid4().hex for _ in range(4))
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO tenants (id, tenant_key, status) VALUES (?, ?, 'active')",
                (tenant_id, "legacy-tenant"),
            )
            connection.exec_driver_sql(
                "INSERT INTO identity_refs (id, tenant_id, issuer, subject_ref) VALUES (?, ?, ?, ?)",
                (identity_id, tenant_id, "test-host", b"legacy-subject"),
            )
            connection.exec_driver_sql(
                "INSERT INTO refund_requests (id, tenant_id, identity_ref_id, request_id, order_ref, amount, currency, reason_ciphertext, request_digest) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (refund_id, tenant_id, identity_id, "legacy-request", b"order-ref", "50.00", "INR", b"reason", "a" * 64),
            )
            connection.exec_driver_sql(
                "INSERT INTO audit_events (id, tenant_id, event_type, aggregate_type, aggregate_ref) VALUES (?, ?, ?, ?, ?)",
                (audit_id, tenant_id, "legacy", "refund", "legacy-request"),
            )
        command.upgrade(config, "head")
        with engine.connect() as connection:
            assert connection.exec_driver_sql(
                "SELECT amount_text FROM refund_requests WHERE request_id = 'legacy-request'"
            ).scalar_one()
            assert connection.exec_driver_sql(
                "SELECT length(event_digest) FROM audit_events WHERE aggregate_ref = 'legacy-request'"
            ).scalar_one() == 64
        engine.dispose()
    finally:
        database_path.unlink(missing_ok=True)


@pytest.mark.skipif(not os.environ.get("BASKET_LANE_TEST_POSTGRES_URL"), reason="disposable PostgreSQL URL not configured")
def test_disposable_postgresql_migrations_and_basic_constraint():
    """Runs only against an explicitly supplied disposable PostgreSQL database."""
    database_url = os.environ["BASKET_LANE_TEST_POSTGRES_URL"]
    if not database_url.startswith(("postgresql+psycopg://", "postgresql://")):
        pytest.fail("BASKET_LANE_TEST_POSTGRES_URL must name a PostgreSQL database")
    previous = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = database_url
    try:
        command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
    finally:
        if previous is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous
    engine = create_engine(database_url)
    assert "refund_requests" in Base.metadata.tables
    with engine.connect() as connection:
        transaction = connection.begin()
        tenant_id = uuid.uuid4()
        identity_id = uuid.uuid4()
        try:
            connection.execute(insert(Tenant).values(id=tenant_id, tenant_key=f"test-{tenant_id}"))
            connection.execute(insert(IdentityRef).values(
                id=identity_id, tenant_id=tenant_id, issuer="test", subject_ref=uuid.uuid4().bytes,
            ))
            with pytest.raises(IntegrityError):
                connection.execute(insert(RefundRequestRow).values(
                    id=uuid.uuid4(), tenant_id=tenant_id, identity_ref_id=identity_id,
                    request_id=f"test-{uuid.uuid4()}", order_ref=b"opaque-order", amount=Decimal("0"),
                    currency="INR", reason_ciphertext=b"opaque", request_digest="a" * 64,
                ))
        finally:
            transaction.rollback()
    engine.dispose()
