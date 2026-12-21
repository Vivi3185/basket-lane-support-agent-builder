# Basket Lane Support Agent Builder

A provider-neutral Python framework and reusable agent skill for building configurable, policy-driven AI customer support agents.

The project provides reusable components for customer conversations, deterministic business-policy evaluation, refund workflows, human approval, orchestration, and persistence.

## Key Features

- **Provider-neutral architecture:** Define business integrations through reusable interfaces and adapter contracts.
- **Policy-driven decisions:** Keep business rules and refund eligibility independent of LLM output.
- **Human approval workflow:** Require explicit approval for sensitive financial operations.
- **Conversation management:** Support multi-turn customer conversations, clarification, and confirmation.
- **Security boundaries:** Separate trusted identity context from untrusted customer messages and model interpretations.
- **Persistence foundation:** Provide SQLAlchemy repositories, database models, migrations, and transaction boundaries.
- **FastAPI interface:** Include an API foundation for integrating the builder with a host application.
- **Reusable agent skill:** Include instructions and templates for adapting the framework to different businesses.

## Architecture

The framework separates its main responsibilities into distinct components:

| Component | Responsibility |
|---|---|
| `policy.py` | Business policy configuration |
| `refund_policy.py` | Deterministic refund eligibility |
| `approval.py` | Human approval workflow |
| `conversation.py` | Conversation handling and state management |
| `orchestration.py` | Support workflow orchestration |
| `ports.py` | Provider and integration contracts |
| `persistence/` | Database models and repositories |
| `api/` | FastAPI application and routes |
| `security/` | Trusted request context |

See [Architecture](docs/architecture.md) for details.

## Technology Stack

- Python
- FastAPI
- SQLAlchemy 2.x
- Alembic
- Pydantic
- PostgreSQL-compatible persistence foundation
- SQLite for local testing
- Pytest
- Docker Compose

## Installation

Use Python 3.10 or newer.

Clone the repository:

```powershell
git clone https://github.com/Vivi3185/basket-lane-support-agent-builder.git
cd basket-lane-support-agent-builder
```

Create and activate a virtual environment.

Windows PowerShell:

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
```

Install dependencies:

```powershell
pip install -r requirements.txt
```

See [Installation Guide](docs/installation.md) for further details.

## Run the Local Demonstration

The project includes a synthetic local demonstration using test-only in-memory adapters. It does not process real refunds or access real customer records.

Run:

```powershell
python -m examples.local_demo --scenario pending
```

Available scenarios:

| Scenario | Demonstration |
|---|---|
| `pending` | Refund request awaiting approval |
| `approved` | Refund request approved through the workflow |
| `rejected` | Refund request rejected |
| `unsupported` | Unsupported currency |
| `ownership` | Customer and order ownership mismatch |
| `ambiguous` | Ambiguous customer request |

For example:

```powershell
python -m examples.local_demo --scenario approved
```

See [Demo Walkthrough](docs/demo.md).

## Testing

Run the builder test suite:

```powershell
python -m pytest -q tests
```

**Release validation result:** 291 passed, 2 skipped.

The skipped tests are optional PostgreSQL integration tests and require `BASKET_LANE_TEST_POSTGRES_URL` pointing to a suitable disposable database.

SQLite and metadata tests do not establish that PostgreSQL-specific behaviour has been verified.

## Reusable Agent Skill

The repository includes a reusable skill at:

```text
.agents/skills/basket-lane-support-agent-builder/
```

It contains:

- `SKILL.md` – Agent skill instructions
- `references/` – Security and architecture guidance
- `templates/` – Business policy and provider adapter templates

See the [Skill README](.agents/skills/basket-lane-support-agent-builder/README.md).

## Configuration

Business policy and provider integration settings are designed to be adapted to the target business.

See [Configuration Guide](docs/configuration.md).

## Current Limitations

This repository is a reusable reference implementation, not a fully deployed production customer-support service.

The host application must still provide and configure:

- Authentication and authorization.
- Tenant identity mapping and staff role enforcement.
- Real order, delivery, and business-system integrations.
- An LLM provider implementation, if conversational LLM support is required.
- Sensitive-data protection and retention controls.
- Outbox delivery worker and operational monitoring.
- Payment-provider integration and real refund execution.

PostgreSQL-specific integration behaviour also requires validation against a real PostgreSQL environment.

Review [Architecture and Trust Boundaries](docs/architecture.md) and [Package Limitations](basket_lane_builder/README.md) before integrating the framework into a production application.

## Project Structure

```text
basket-lane-support-agent-builder/
├── .agents/
│   └── skills/
├── basket_lane_builder/
│   ├── api/
│   ├── persistence/
│   └── security/
├── docs/
├── examples/
├── migrations/
├── tests/
├── .env.example
├── alembic.ini
├── compose.yaml
├── requirements.txt
└── README.md
```

## License

No license has been specified yet. Check the applicable source-project and challenge terms before choosing a license or granting redistribution rights.