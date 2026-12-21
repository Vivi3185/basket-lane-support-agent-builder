# Basket Lane Builder contracts

## Reusable release entry points

This package is the reusable provider-neutral builder layer. For local setup,
see [installation](../docs/installation.md), [business configuration](../docs/configuration.md),
[architecture](../docs/architecture.md), and the [synthetic demo](../docs/demo.md).
The generic demo uses synthetic customer/order values and `basket_lane_builder.testing`
fakes only. It does not read `data/orders.json` or `data/policy.json`, contact a
provider, or execute a refund. The skill instructions and provider templates live
under `.agents/skills/basket-lane-support-agent-builder/`.

The reusable core contracts do not by themselves authenticate customers, authorize
staff, minimize data for a real model, provide provider-side idempotency, encrypt
durable payloads, deliver outbox events, or implement real order, delivery,
ticketing, LLM, or payment integrations. See the later persistence and API sections
for the exact host responsibilities.

This package defines reusable, provider-neutral types and interfaces for building a customer support agent. It does
not connect to a store, delivery service, ticketing system, identity provider, or payment processor. Implementations
must be supplied by a host application and reviewed before use with real customer data or financial actions.

## Modules

- `models.py` defines immutable typed values for customer identity, order summaries, delivery status, refund requests,
  human approval decisions, and audit events. Monetary fields use `Decimal`.
- `ports.py` defines Python `Protocol` interfaces for order lookup, delivery tracking, refund requests, human approval,
  and audit recording. These are contracts only; no integration is included.
- `policy.py` defines `PolicyConfiguration` and `PolicyValidationError`. It validates currency shape, a positive
  integer refund window, and finite positive `Decimal` refund limits.
- `__init__.py` documents the package and exports the main value models and policy configuration.

## Stage 4 integration boundary

- `ports.py` defines provider-neutral identity, order, delivery, policy, review, refund execution, and audit contracts.
- `orchestration.py` checks trusted identity and order ownership, uses the deterministic refund evaluator, creates
  requests through the authoritative Stage 3 `ApprovalWorkflow`, verifies its stored approved record, re-fetches order
  and policy data, and then invokes the refund execution contract with the approval request ID as idempotency key.
- `integration_models.py` defines immutable approved commands and distinct confirmed-success, confirmed-failure, and
  unknown execution outcomes.
- `adapter_config.py` validates timeout/retry settings for host adapter factories; it does not implement networking.
- `errors.py` contains provider-neutral failures, including explicit audit failure outcomes after execution attempts.
- `testing/fakes.py` contains test-only in-memory adapters. These fakes do not contact external services or process money.
- `InMemoryRefundIntakeStore` deduplicates equivalent requests within one orchestrator process and lets publication
  retries reuse the existing Stage 3 approval request.

No production identity provider, order store, courier, approval UI, or payment adapter is included.
The older `HumanApprover` and `RefundRequester` protocols remain for compatibility but are not used by the Stage 4
orchestrator; approval status must come from `ApprovalWorkflow`, and execution must use `RefundExecutionAdapter`.
`AuthenticatedPrincipal` and `CustomerIdentity` are values, not proof of authentication; the host must supply them from
trusted authenticated context and enforce current permissions. Provider adapters must enforce their own deadlines and
stable idempotency semantics. An execution timeout is reported as an unknown outcome. Stage 6.4 adds optional SQLAlchemy
repositories for approvals, audit, intake deduplication, conversation state, idempotency records, and an outbox. The
API does not wire them automatically and PostgreSQL behavior was not verified here. Hosts must explicitly compose them
and provide identity mapping and payload protection. Durable approval mutations require an explicit shared unit of
work. The Stage 4 execution-command cache remains process-local; durable execution intent is still needed to preserve
the exact original command and order revision across restarts. Stage 6.4 stores outbox events and offers lease
primitives, but does not deliver events. Review providers must deduplicate publication by approval request ID. A
versioned repository and refund adapter must compare the optional order revision atomically with execution. The
adapter/provider must atomically honor the request ID idempotency key across workers, reject same-key/different-payload
requests, and provide query-only reconciliation for unknown outcomes. Provider-side guarantees remain host/provider
contracts.

## Stage 5 conversational layer

- `conversation.py` performs deterministic intent/entity handling, asks for missing details, and calls only Stage 4
  tracking or refund-intake methods. Refund intake requires an explicit customer confirmation after the controller
  displays the parsed order, amount, currency, and exact refund reason. The reason is an explicit slot and can be
  supplied or updated over multiple turns. Changing a confirmed detail clears confirmation and requires a new one.
  Confirmation uses aware UTC creation/expiry timestamps and expires at the configured boundary. Customer-facing factual replies are templates populated from typed
  Stage 4 results; the LLM does not generate or change business facts. The controller never invokes refund execution.
- `conversation_models.py` contains typed intents, turns, untrusted model interpretations, and session/customer-scoped
  state. `conversation_schema.py` rejects malformed JSON, duplicate keys, unknown/extra fields, and oversized values.
- `conversation_ports.py` defines provider-neutral LLM, host-provided sensitive-data filtering,
  compare-and-swap conversation-state, and human-support handoff contracts. LLM calls are suppressed when the filter
  is absent, raises, or cannot return a bounded safe input. `conversation_prompts.py` sends only the filtered latest
  customer turn as untrusted data and also redacts common contact and secret patterns. These are minimization measures;
  neither heuristic redaction nor a host filter proves that every sensitive value has been detected.
- LLM requests include the exact JSON schema text and a validated timeout. Concrete providers must enforce the
  deadline, keep tools disabled, and fail within it; this package does not implement a provider client. Timeout,
  malformed output, and provider exceptions use deterministic fallback and cannot trigger an action.
- `testing/conversation_fakes.py` contains test-only fakes; it has no network or business integrations.

The host must call the controller with the authenticated customer and a session identifier from trusted context.
LLM output is never used for identity, order ownership, policy, approval, or execution. Order IDs and amounts used for
actions must be found and parsed deterministically from customer text; ambiguous amounts/currencies prompt for
clarification. State writes use an expected version so stale concurrent turns fail before Stage 4 is called. The fake
state store is process-local and non-durable; production needs an authenticated, durable store with atomic
compare-and-swap, session/customer isolation, encryption and access controls, bounded retention, and verified deletion
procedures. Conversation turns and refund reasons may contain personal information, so the host must minimize what it
stores and apply its retention/deletion policy. No heuristic can guarantee complete detection of credentials or
personal data in arbitrary text. No real LLM provider or external handoff adapter is included.

The tests in `tests/test_builder_interfaces.py` and `tests/test_builder_policy.py` use only local, self-contained
values. They do not load or expose assignment-generated data.

## Stage 6.2 FastAPI application shell

Install the project dependencies in the active virtual environment:

```powershell
.\venv\Scripts\python.exe -m pip install -r requirements.txt
```

The API factory is `basket_lane_builder.composition.create_application`. A host
must provide an existing `ConversationController`, its matching
`ConversationStateStore`, a readiness probe, and an authentication provider.
There is no built-in identity provider or fake production composition. If the
host does not provide authentication, protected routes return `401`; if services
are not composed, readiness and protected business routes return `503`.

The package exports `basket_lane_builder.api.app:app` as a health-only local
shell. Its protected routes deny access and `/ready` reports `not_ready` until
the host composes real dependencies. It can be run locally for a liveness check
with:

```powershell
.\venv\Scripts\python.exe -m uvicorn basket_lane_builder.api.app:app --reload --host 127.0.0.1 --port 8000
```

For a functional customer API, the host must instead export an object returned
by `create_application(...)` and run that host module with Uvicorn.

The customer routes are:

- `GET /live` — process liveness only.
- `GET /ready` — calls the host's readiness probe and returns only `ready` or
  `not_ready`.
- `POST /api/v1/conversations` — creates a server-generated conversation ID and
  processes the initial customer message.
- `POST /api/v1/conversations/{conversation_id}/messages` — continues an owned
  conversation through the Stage 5 controller.
- `GET /api/v1/conversations/{conversation_id}` — returns intent, version, and
  active/awaiting-confirmation status only.

The host authentication provider must validate the incoming credential and
construct `TrustedRequestContext` from trusted middleware or gateway state. It
must supply the tenant, customer subject, authenticated status, and relevant
authorization context. The context value is not proof of authentication, and
the API never accepts tenant or customer identity from the request body. The
Stage 5 session key is namespaced with the trusted tenant and server-generated
conversation ID, and every state access also uses the trusted customer subject.

The health-only API shell does not construct persistence adapters. Stage 6.4
provides tenant-bound durable repositories with database CAS and transaction
helpers, but the host must compose them with trusted tenant context and
host-provided identity mapping and payload protection. Rate limiting, real
authentication, external adapters, and an outbox publisher are not implemented.
The API rejects declared request
bodies over 8 KiB and validates message length; the host ASGI server or reverse
proxy must also cap streamed/chunked bodies. API errors do not return provider
details or validation inputs. Run the API and existing builder tests with:

```powershell
.\venv\Scripts\python.exe -m pytest -q tests/test_builder_api.py tests/test_builder_interfaces.py tests/test_builder_policy.py tests/test_builder_refund_policy.py tests/test_builder_approval.py tests/test_builder_orchestration.py tests/test_builder_adapter_contracts.py tests/test_builder_conversation.py tests/test_builder_conversation_contracts.py
```

## Stage 6.3 PostgreSQL foundation

Stage 6.3 adds SQLAlchemy 2.x schema models and Alembic migrations. Models in
`persistence/models/` cover tenants,
opaque identity references, encrypted conversation state, refund and approval
records, audit events, idempotency, refund-intake deduplication, and an outbox.
Conversation messages are not stored in a separate table: this stage keeps one
opaque protected state payload and avoids adding another raw message-retention
path.

### Local database

Install the dependencies from `requirements.txt`, then copy the local example
configuration and start PostgreSQL:

```powershell
Copy-Item .env.example .env
docker compose up -d postgres
docker compose ps
```

Change the example password before use. `.env` is ignored by Git. `DATABASE_URL`
must use `postgresql+psycopg://` or SQLite for tests; `DB_POOL_SIZE`,
`DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT_SECONDS`, `DB_POOL_RECYCLE_SECONDS`, and
`DB_POOL_PRE_PING` configure the connection pool. The engine is created
explicitly and does not connect at import time. The host owns shutdown and must
call `engine.dispose()`. `session_scope()` commits successful transactions,
rolls back errors, and closes the session.

Apply or inspect schema migrations with:

```powershell
$env:DATABASE_URL = "postgresql+psycopg://basket_lane_dev:local-only-change-me@localhost:5432/basket_lane"
.\venv\Scripts\alembic.exe upgrade head
.\venv\Scripts\alembic.exe current
Remove-Item Env:DATABASE_URL
```

PowerShell does not automatically load `.env` for Python processes. Export the
matching local URL (or configure `DATABASE_URL` through the host's environment)
before running Alembic.

Alembic migrations are the schema lifecycle. `Base.metadata.create_all()` is
used only in isolated SQLite tests and is not a production migration path.
Stop the service while preserving its volume with `docker compose down`. A
full local reset that deletes database contents is `docker compose down -v`.

### Database tests and limitations

Run the new database tests with:

```powershell
.\venv\Scripts\python.exe -m pytest -q tests/test_builder_persistence.py
```

Most database tests use SQLite to check model constraints, migration execution,
metadata consistency, and session lifecycle. SQLite is not PostgreSQL coverage.
An explicitly disposable PostgreSQL database can be supplied with
`BASKET_LANE_TEST_POSTGRES_URL` to enable the PostgreSQL migration test; it runs
migrations against that database, so never point it at a production or valued
database. Stage 6.4 adds a repository smoke test using the same URL. This
environment had no Docker executable or PostgreSQL server available during
Stage 6.3/6.4 testing.

The schema stores identity, order, session, reason, state, and result values as
opaque references or ciphertext where applicable. Schema alone provides no
encryption, key management, tenant provisioning, authorization, or
retention/deletion job.

## Stage 6.4 durable workflow persistence

The optional implementations are in `persistence/repositories.py` and
`persistence/outbox.py`:

- `SqlAlchemyConversationStateStore` implements the existing conversation
  store contract with tenant/customer-scoped reads and version-conditioned CAS.
- `SqlAlchemyApprovalStore` implements the existing approval store contract;
  its conditional transition update also chooses `expired` at database
  statement time.
- `SqlAlchemyRefundIntakeStore` uses a tenant-scoped unique digest and verifies
  the protected complete canonical identity before reuse. It groups approval,
  audit, intake-key, and outbox writes in one transaction.
- `SqlAlchemyAuditSink` appends minimized, protected details and stages
  approval lifecycle events in the outbox. Identical event ID/content repeats
  are idempotent; changed content raises `AuditEventConflict`.
- `SqlAlchemyIdempotencyStore` persists payload-bound outcomes, including
  unknown and reconciled states. It is a ledger, not provider-side execution
  idempotency.
- `SqlAlchemyOutboxStore` supports deduplicated enqueue and versioned worker
  lease, release, and mark-published operations. It does not deliver events.

### Transaction ownership

Durable approval `create`, `approve`, `reject`, and `cancel` mutations require
an explicit `SqlAlchemyUnitOfWork` using the exact same `sessionmaker` instance
as the approval store and audit sink. They fail before mutation when that
boundary is absent. Wrap the complete workflow call:

```python
with SqlAlchemyUnitOfWork(session_factory):
    approval_workflow.approve(request_id, trusted_principal)
```

The approval state, audit row, and associated outbox row share one SQL session
and commit together. Exceptions roll back all writes. Durable refund intake
opens this boundary around its callback automatically; it joins a matching
already-active unit of work. The boundary does not publish to a human-review
provider. Nested unit-of-work boundaries are rejected. Do not share a unit of
work across concurrent tasks.

### Host contracts, tests, and limits

`PersistenceScope` requires a tenant UUID, issuer, `TenantIdentityMapper`, and
`PayloadProtector`. The package defines these contracts but provides no
production mapper, cryptography, or key management. The host must supply a
tenant-scoped opaque subject mapping and authenticated encryption before storing
protected fields. The API shell does not construct or select these repositories.

SQLite tests exercise repository behavior and local concurrency, but do not
prove PostgreSQL behavior. Two opt-in PostgreSQL tests require
`BASKET_LANE_TEST_POSTGRES_URL` to point at a disposable database; they run
migrations and repository smoke checks there. Do not use a production or valued
database. PostgreSQL migration, advisory-lock, and `SKIP LOCKED` behavior must
not be treated as verified when those tests are skipped.

The Stage 4 execution-command cache remains in memory, and the durable
idempotency ledger is not wired into the refund adapter. Provider-side atomic
idempotency and query-only reconciliation remain required. Outbox event delivery,
retention/deletion jobs, real authentication, authorization, tenant provisioning,
and production adapters remain absent.

Complete builder regression command:

```powershell
.\venv\Scripts\python.exe -m pytest -q tests/test_builder_api.py tests/test_builder_interfaces.py tests/test_builder_policy.py tests/test_builder_refund_policy.py tests/test_builder_approval.py tests/test_builder_orchestration.py tests/test_builder_adapter_contracts.py tests/test_builder_conversation.py tests/test_builder_conversation_contracts.py tests/test_builder_persistence.py tests/test_builder_persistence_repositories.py
```
