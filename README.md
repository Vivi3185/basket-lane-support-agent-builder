# Basket Lane Support Agent Builder

**A provider-neutral Python framework for building configurable, policy-driven AI customer support agents.**

Basket Lane Support Agent Builder provides reusable components for customer conversations, deterministic business-policy evaluation, refund intake, human approval workflows, orchestration, and optional durable persistence.

The central design principle is simple:

**AI can help understand customer requests, but business rules and financial authorization remain under deterministic application control.**

The project also includes a reusable agent skill that helps developers adapt the framework to different businesses and their existing service providers.

---

## Table of Contents

- [Project Overview](#project-overview)
- [Problem Statement](#problem-statement)
- [Key Features](#key-features)
- [System Architecture](#system-architecture)
- [How the Workflow Works](#how-the-workflow-works)
- [Technology Stack](#technology-stack)
- [Project Structure](#project-structure)
- [Security and Trust Boundaries](#security-and-trust-boundaries)
- [Persistence and Database Design](#persistence-and-database-design)
- [Installation and Setup](#installation-and-setup)
- [Business Configuration](#business-configuration)
- [Running the Demonstration](#running-the-demonstration)
- [API Overview](#api-overview)
- [Testing and Validation](#testing-and-validation)
- [Reusable Agent Skill](#reusable-agent-skill)
- [Current Limitations](#current-limitations)
- [Future Improvements](#future-improvements)
- [Documentation](#documentation)

---

## Project Overview

Traditional customer support automation often combines natural-language processing, business rules, customer data, and external service integrations in a single application.

This project explores a more modular approach.

The framework separates conversational understanding, deterministic policy evaluation, approval management, workflow orchestration, and external provider integrations.

It is designed as a reusable foundation rather than a business-specific, fully deployed customer support service.

The framework can be adapted to businesses that need workflows such as:

- Order tracking and delivery inquiries.
- Refund request intake.
- Customer identity and order ownership validation.
- Human review and approval.
- Auditable business operations.
- Integration with existing order, delivery, ticketing, and payment systems.

## Problem Statement

An AI customer support agent must do more than understand natural-language messages.

It must also ensure that:

- Customers can access only their own information.
- Refund requests comply with business policies.
- Ambiguous requests are clarified before action.
- Sensitive financial operations require authorized human review.
- Language models cannot override business rules.
- External service failures do not result in unsafe duplicate operations.

A language model should not be treated as an authorization mechanism.

This framework addresses these concerns through explicit application boundaries, typed interfaces, deterministic validation, approval workflows, and host-controlled integrations.

## Key Features

### 1. Provider-Neutral Architecture

The framework uses reusable Python interfaces and protocols instead of depending on a particular store, courier, ticketing platform, identity provider, LLM, or payment processor.

Host applications provide the required implementations.

### 2. Deterministic Business Policy

Refund eligibility is evaluated using application logic rather than model-generated decisions.

The policy evaluator checks conditions such as:

- Supported currency.
- Positive refund amount.
- Delivered order status.
- Refund request time window.
- Requested amount against the amount paid.
- Configured maximum refund amount.

### 3. Human Approval Workflow

Refund intake and refund execution are separate operations.

The approval workflow supports explicit approval, rejection, cancellation, and expiry states.

Approval is associated with a specific immutable request rather than an unrestricted conversational instruction.

### 4. Multi-Turn Conversation Management

The conversation controller supports:

- Intent identification.
- Deterministic entity and slot extraction.
- Missing-information clarification.
- Order and refund detail collection.
- Explicit confirmation before refund intake.
- Conversation state management.
- Human support handoff contracts.

### 5. Security-Oriented Design

The framework separates trusted identity context from untrusted customer messages and model interpretations.

It also includes structured validation, bounded model interpretation, state version checks, and explicit authorization boundaries.

### 6. Persistence Foundation

Optional SQLAlchemy repositories and database migrations support durable workflow components, including approval records, audit events, conversation state, idempotency records, refund intake, and outbox events.

### 7. FastAPI Application Foundation

A FastAPI application shell provides health endpoints and host-composed conversation routes.

The host application must supply authentication and the required service dependencies.

### 8. Reusable Agent Skill

The repository includes a reusable skill with instructions, security guidance, business policy templates, and provider adapter templates.

---

## System Architecture

The framework follows a layered architecture in which the host application supplies trusted identity context and business integrations.

### Architecture Diagram

```mermaid
flowchart TD
    A[Customer Message] --> B[Host API and Trusted Identity]
    B --> C[Conversation Controller]

    C --> D[Deterministic Parsing]
    C --> E[Optional Constrained LLM]

    D --> F[Clarification and Confirmation]
    E --> F

    F --> G[Support Orchestrator]

    G --> H[Identity and Order Validation]
    H --> I[Deterministic Refund Policy]

    I --> J[Approval Workflow]
    J --> K[Human Review]

    K --> L[Approved Request]
    L --> M[Separately Gated Execution Interface]

    G --> N[Audit and Persistence]
    J --> N
```

### Main Architectural Layers

| Layer | Responsibility |
|---|---|
| Host application | Authentication, trusted identity, tenant context, and service composition |
| Conversation layer | Intent handling, slot collection, clarification, and confirmation |
| Orchestration layer | Coordinates order validation, policy evaluation, and approval intake |
| Policy layer | Deterministic business-rule evaluation |
| Approval layer | Human approval and workflow state management |
| Persistence layer | Optional durable repositories and transaction boundaries |
| Provider adapters | Host implementations for external business systems |

See [Architecture and Trust Boundaries](docs/architecture.md).

## How the Workflow Works

A typical refund request follows this sequence:

**Step 1 – Customer Message**

The customer submits a message requesting a refund.

**Step 2 – Intent and Information Collection**

The conversation controller identifies the request and collects the required information, including order ID, amount, currency, and refund reason.

**Step 3 – Clarification**

If required information is missing or ambiguous, the controller asks the customer for clarification.

**Step 4 – Explicit Confirmation**

The controller displays the parsed refund details and requires explicit customer confirmation before submitting refund intake.

**Step 5 – Identity and Order Validation**

The Stage 4 orchestrator uses trusted host identity context and authoritative order information to verify ownership and retrieve relevant order details.

**Step 6 – Policy Evaluation**

The deterministic policy evaluator checks refund eligibility against the current business configuration.

**Step 7 – Human Review**

An eligible request enters the authoritative approval workflow.

**Step 8 – Approval or Rejection**

An authorized human reviewer approves or rejects the request.

**Step 9 – Separate Execution Boundary**

Refund execution is exposed through a separate integration interface. Actual execution requires host/provider implementation, revalidation, stable provider-side idempotency, and reconciliation.

Approval alone does not execute a refund.

---

## Technology Stack

| Technology | Purpose |
|---|---|
| Python | Core application and workflow logic |
| FastAPI | API application foundation |
| SQLAlchemy 2.x | Database models and repositories |
| Alembic | Database schema migrations |
| Pydantic | API schema validation |
| PostgreSQL | Intended durable database integration |
| SQLite | Local database and repository testing |
| Pytest | Automated testing |
| Docker Compose | Local PostgreSQL service configuration |
| TOML | Synthetic business configuration |

---

## Project Structure

```text
basket-lane-support-agent-builder/
│
├── .agents/
│   └── skills/
│       └── basket-lane-support-agent-builder/
│           ├── SKILL.md
│           ├── README.md
│           ├── references/
│           └── templates/
│
├── basket_lane_builder/
│   ├── api/
│   │   ├── app.py
│   │   ├── dependencies.py
│   │   ├── routes/
│   │   └── schemas.py
│   │
│   ├── persistence/
│   │   ├── models/
│   │   ├── repositories.py
│   │   ├── outbox.py
│   │   ├── session.py
│   │   └── unit_of_work.py
│   │
│   ├── security/
│   ├── testing/
│   ├── approval.py
│   ├── conversation.py
│   ├── orchestration.py
│   ├── policy.py
│   ├── refund_policy.py
│   └── ports.py
│
├── docs/
│   ├── architecture.md
│   ├── configuration.md
│   ├── demo.md
│   └── installation.md
│
├── examples/
│   ├── demo_app.py
│   ├── demo_config.py
│   ├── demo_config.toml
│   └── local_demo.py
│
├── migrations/
│   └── versions/
│
├── tests/
│
├── .env.example
├── alembic.ini
├── compose.yaml
├── requirements.txt
└── README.md
```

## Security and Trust Boundaries

Security is treated as an architectural responsibility rather than an LLM prompt instruction.

Important design decisions include:

- Customer identity is supplied through trusted host context.
- Customer messages are treated as untrusted input.
- LLM interpretations cannot establish identity or authorize financial actions.
- Business facts are populated from verified application results.
- Refund intake requires explicit confirmation of the parsed details.
- Changes to confirmed details require renewed confirmation.
- Ambiguous order IDs, amounts, and currencies require clarification.
- Conversation state writes use expected-version checks.
- Human approval is handled through an authoritative workflow.
- Sensitive-data filtering is a host integration responsibility.

The framework includes defensive parsing and data-minimization measures, but these do not guarantee detection of every sensitive value or prompt-injection attempt.

## Persistence and Database Design

The optional persistence layer uses SQLAlchemy models, repositories, and Alembic migrations.

The schema includes models for:

- Tenant records.
- Opaque identity references.
- Conversation state.
- Refund intake.
- Approval records.
- Audit events.
- Idempotency records.
- Outbox events.

### Transaction Management

Durable approval mutations use an explicit shared SQLAlchemy unit of work.

Approval state changes, associated audit records, and outbox records are committed together or rolled back together.

### Audit and Idempotency

The persistence layer includes audit event content-integrity checks and payload-bound idempotency records.

The idempotency ledger is not equivalent to provider-side execution idempotency. Real payment providers must enforce atomic idempotency and support reconciliation of uncertain outcomes.

### Outbox

The outbox implementation supports deduplicated enqueue and versioned lease operations.

It does not include a production event-delivery worker.

### Database Validation

SQLite tests cover local repository behaviour, but they do not establish PostgreSQL-specific correctness.

Optional PostgreSQL integration tests require a disposable database and must not be pointed at production or valuable data.

See [Package Contracts and Persistence Limitations](basket_lane_builder/README.md).

---

## Installation and Setup

### Prerequisites

- Python 3.11 or newer.
- Git.
- Windows PowerShell, Linux, or macOS terminal.

### Clone the Repository

```bash
git clone https://github.com/Vivi3185/basket-lane-support-agent-builder.git
cd basket-lane-support-agent-builder
```

### Create a Virtual Environment

Windows PowerShell:

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
```

Linux/macOS:

```bash
python3 -m venv venv
source venv/bin/activate
```

### Install Dependencies

```bash
python -m pip install -r requirements.txt
```

For additional setup details, see [Installation Guide](docs/installation.md).

---

## Business Configuration

The repository includes a synthetic example configuration at:

`examples/demo_config.toml`

Example:

```toml
[business]
name = "Northwind Demo Shop"
support_identity = "Northwind Demo Support"

[refund_policy]
currency = "CAD"
refund_window_days = 30
maximum_refund_amount = "250.00"
manager_approval_limit = "100.00"
request_expiry_days = 7
human_approval_required = true
```

Money values are represented as decimal strings.

The configuration demonstrates how business-specific policy values can be reviewed and validated.

The current configuration loader is demonstration code, not a general runtime configuration service. The manager approval limit does not implement automatic tiered approval: eligible requests still enter human review.

Provider credentials must never be placed in business configuration or passed to the LLM.

See [Configuration Guide](docs/configuration.md).

---

## Running the Demonstration

The repository contains a synthetic local demonstration that composes the actual conversation controller, Stage 4 orchestrator, Stage 3 approval workflow, and explicitly test-only in-memory adapters.

Run from the project root:

```powershell
python -m examples.local_demo
```

### Available Scenarios

| Scenario | Expected Behaviour |
|---|---|
| `pending` | Refund request enters the pending approval workflow |
| `approved` | Approval workflow returns an approved request |
| `rejected` | Approval workflow returns a rejected request |
| `unsupported` | Unsupported currency is clarified without creating review work |
| `ownership` | Ownership mismatch prevents order information disclosure |
| `ambiguous` | Vague customer request receives a clarification prompt |

Run an individual scenario:

```powershell
python -m examples.local_demo --scenario pending
```

Other examples:

```powershell
python -m examples.local_demo --scenario approved
python -m examples.local_demo --scenario rejected
python -m examples.local_demo --scenario unsupported
python -m examples.local_demo --scenario ownership
python -m examples.local_demo --scenario ambiguous
```

### Demonstration Safety

The local demonstration:

- Uses synthetic customer and order information.
- Uses test-only in-memory adapters.
- Does not contact real business providers.
- Does not execute actual refunds.
- Keeps the fake refund execution count at zero.
- Demonstrates the separation between customer confirmation, human approval, and execution.

Approval in the demonstration is not evidence of real payment execution.

See [Synthetic Demo Walkthrough](docs/demo.md).

---

## API Overview

The package includes a FastAPI application foundation.

Available routes include:

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/live` | Process liveness |
| GET | `/ready` | Host readiness status |
| POST | `/api/v1/conversations` | Create a conversation |
| POST | `/api/v1/conversations/{conversation_id}/messages` | Continue a conversation |
| GET | `/api/v1/conversations/{conversation_id}` | Retrieve limited conversation status |

The exported application shell is health-only until a host composes the required dependencies.

A functional customer API requires a host-provided authentication provider, conversation controller, state store, readiness probe, and trusted request context.

The API does not implement authentication or automatically configure durable persistence.

---

## Testing and Validation

The builder test suite can be executed with:

```powershell
python -m pytest -q tests
```

### Recorded Release Validation

| Result | Count |
|---|---:|
| Passed | 291 |
| Skipped | 2 |
| Failed | 0 |

**Total: 291 passed, 2 skipped.**

The two skipped tests are optional PostgreSQL integration tests requiring `BASKET_LANE_TEST_POSTGRES_URL` to point to a disposable PostgreSQL database.

These results represent the recorded release validation. They do not establish that PostgreSQL-specific behaviour has been verified.

---

## Reusable Agent Skill

The repository includes a reusable agent skill located at:

`.agents/skills/basket-lane-support-agent-builder/`

It contains:

- `SKILL.md` – Main skill instructions.
- `references/security-architecture.md` – Security and architectural guidance.
- `templates/business-policy.toml` – Business policy configuration template.
- `templates/provider_adapters.py` – Provider adapter implementation shapes.

The skill helps developers inspect a target project and adapt the provider-neutral framework to its business policies and integration contracts.

It is prompt-and-template guidance, not an installed service or a production provider.

See [Skill Documentation](.agents/skills/basket-lane-support-agent-builder/README.md).

---

## Current Limitations

This project is a reusable reference implementation, not a fully deployed production customer-support platform.

The host application must still supply and validate:

- Authentication and authorization.
- Tenant provisioning and identity mapping.
- Staff role enforcement.
- Real order and delivery integrations.
- Human review and support handoff integrations.
- A real LLM provider, if required.
- Sensitive-data filtering and protected payload storage.
- Encryption and key management.
- Conversation retention and deletion procedures.
- Outbox event delivery worker.
- Production monitoring and operational controls.
- Real payment-provider integration and refund execution.
- Provider-side atomic idempotency and reconciliation.

PostgreSQL-specific migrations, advisory-lock behaviour, and `SKIP LOCKED` behaviour require validation in a real PostgreSQL environment.

Review the architecture and package documentation before connecting this framework to real customer information or financial operations.

---

## Future Improvements

Potential areas for further development include:

- Production-ready authentication and authorization integration.
- Concrete order, delivery, and ticketing adapters.
- A provider-backed LLM implementation with bounded input and output handling.
- Durable execution-intent storage and provider reconciliation.
- An outbox delivery worker with retry and dead-letter handling.
- Automated PostgreSQL integration testing.
- Operational monitoring and structured observability.
- A demonstration UI for customer and staff workflows.
- Additional multilingual and adversarial conversation tests.

These are future integration and development areas, not claims about current functionality.

---

## Documentation

| Document | Description |
|---|---|
| [Installation](docs/installation.md) | Environment setup and installation |
| [Architecture](docs/architecture.md) | System architecture and trust boundaries |
| [Configuration](docs/configuration.md) | Business configuration and adapter wiring |
| [Demo](docs/demo.md) | Synthetic local demonstration |
| [Package README](basket_lane_builder/README.md) | Detailed package contracts and persistence limitations |
| [Agent Skill](.agents/skills/basket-lane-support-agent-builder/README.md) | Reusable skill and templates |

---

## License

No license has been specified yet.
