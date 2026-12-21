# Installation and setup

## Local source checkout

Use Python 3.11 or newer for the TOML-based examples (the core package has no LLM or database requirement for its in-memory flows). From the repository root:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

The existing dependencies include FastAPI, SQLAlchemy, Alembic, and the PostgreSQL driver for the API and optional persistence layers. The synthetic demo uses only the standard library and the project's own package.

## Install the builder skill

For a compatible coding agent that discovers `SKILL.md` folders, keep or copy `.agents/skills/basket-lane-support-agent-builder/` into the repository's `.agents/skills/` directory. For a user-level installation, copy the same folder beneath the agent's documented user skill directory (commonly `~/.agents/skills/`). Restart or refresh the agent so it discovers the skill, then ask it to configure or scaffold support for a named business. Exact discovery rules depend on the host agent; this repository does not install into an agent application.

The skill is instructions and templates, not a hosted service or Python plugin. Review `SKILL.md` and provide non-secret business requirements and port contracts. Never paste credentials or real customer records into an LLM conversation.

## Verify the local builder

```powershell
python -m pytest -q tests
```

The collected automated tests are under `tests/`. Root-level `test_*.py` files include manual smoke scripts; some call a local LLM endpoint at import time and should be run manually only when intended. The two opt-in PostgreSQL tests run only when `BASKET_LANE_TEST_POSTGRES_URL` points to a disposable database. SQLite and metadata tests are not evidence of PostgreSQL verification. See [configuration](configuration.md) and the root README for PostgreSQL and migration commands.
