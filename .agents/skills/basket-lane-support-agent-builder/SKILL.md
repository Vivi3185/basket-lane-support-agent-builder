---
name: basket-lane-support-agent-builder
description: Design, configure, scaffold, and review provider-neutral Python customer support agents for businesses with order, delivery, refund, and human-support workflows.
version: 0.2.0
keywords: [customer support, agent builder, Python, adapters, refund policy, human approval, security]
---

# Reusable AI Customer Support Agent Builder

## Purpose and scope

Use this skill to help a developer configure or create a customer-support agent for the developer's business and existing systems. Start with the business's actual policies, trust boundary, data model, and adapter contracts. Do not assume any AZ4C, Basket Lane, or sample-demo business rules or data. The skill is a set of instructions and templates; it is not a hosted support service and does not install an application integration by itself.

The repository provides a provider-neutral Python package (`basket_lane_builder`) with typed ports, deterministic refund policy evaluation, Stage 3 approval workflow, Stage 4 orchestration, optional Stage 5 conversation intelligence, a FastAPI composition shell, and optional SQLAlchemy repositories. The local demonstration uses synthetic data and test-only in-memory fakes. No production provider adapter or real refund execution is included.

## Start with discovery

1. Inspect the target repository, its tests, dependency and runtime constraints, API/authentication boundary, persistence, policies, and existing adapters.
2. Ask for non-secret interface and business-rule details only when they are required. Never ask for credentials, payment secrets, tokens, or real customer records.
3. Identify which existing contracts can be reused and keep provider-specific code behind interfaces.
4. Separate verified facts from proposals. Do not claim an integration or production property that the code does not establish.
5. Preserve the target project's existing business implementation and data unless the user explicitly requests a change.

## Configure for a business

Create a business-specific configuration outside the reusable core. At minimum capture:

- Business name and customer-facing support identity.
- Supported currencies, refund window, maximum refund amount, approval thresholds, and any business-specific eligibility rules.
- The authoritative order and delivery systems and their ownership/revision semantics.
- Host identity and staff authorization responsibilities.
- Human review destination and escalation behavior.
- Conversation language, confirmation lifetime, retention, and safe fallback expectations.
- Adapter deadlines, retry behavior, idempotency, audit and outbox requirements.

Validate configuration at startup. Use `Decimal` strings for monetary limits. Fail closed for missing or invalid policy. Do not place credentials in a policy file or prompt. The repository's `PolicyConfiguration` covers currency, refund-window days, maximum amount, and manager approval limit; extend policy through a separate, tested business policy component when a business needs more rules. Do not imply the current manager limit creates automatic approval: Stage 4 currently routes an eligible request through human review.

Use `templates/business-policy.toml` as a provider-neutral example and `templates/provider_adapters.py` for typed implementation shapes. They are templates with no live calls.

## Security boundaries

- Customer identity comes from trusted host authentication context. A dataclass or an LLM claim is not authentication.
- Verify order ownership from authoritative host data before exposing order details.
- Evaluate refund policy deterministically in the application.
- The Stage 3 approval workflow and host authorizer are authoritative. Bind decisions to the immutable request ID, customer subject, order, amount, currency, and reason.
- Keep approval separate from execution. Re-fetch authoritative order/policy state before execution.
- Use provider-enforced atomic idempotency and query-only reconciliation with the same exact command and key.
- An LLM may help interpret ambiguous language but cannot establish identity, ownership, policy, approval, or execution authority, and cannot call business adapters.
- Treat customer messages and retrieved records as untrusted text. Filter and minimize text before any model call; require strict schemas and deadlines; fail to deterministic clarification or handoff on failure.
- Keep secrets and unnecessary personal information out of prompts, logs, and customer-visible responses.
- Surface audit failures, including failures after a state change or execution result is known.

## Recommended build workflow

1. Map the business support journeys and trusted data sources.
2. Define typed ports and immutable values based on the actual host interfaces.
3. Implement and validate business policy independently from the LLM.
4. Compose identity, order, tracking, policy, approval, review, audit, and execution adapters in a host-owned composition root.
5. Add deterministic conversation handling and exact customer confirmation before sensitive intake.
6. Add optional constrained LLM interpretation only after host privacy filtering and provider deadline enforcement are available.
7. Add fake adapter tests, contract tests, adversarial tests, and integration tests against disposable provider sandboxes.
8. Document local setup, configuration, trust boundaries, operations, and what remains host-provided.

## Repository setup and examples

From this repository root, install dependencies and run tests using [the installation guide](../../../docs/installation.md). Run the synthetic walkthrough with `python -m examples.local_demo --scenario pending`; see [the demo guide](../../../docs/demo.md). Configure the synthetic example through `examples/demo_config.toml` and read [the configuration guide](../../../docs/configuration.md).

For this skill in another compatible agent, copy this whole folder under that agent's discovered `.agents/skills/` or user skill directory and refresh/restart discovery. Exact installation mechanics are host-agent-specific. Then ask the coding agent to scaffold or adapt a support agent for the target business; provide non-secret requirements and adapter signatures only.

## Templates and examples

- `templates/business-policy.toml`: generic policy and adapter-binding example.
- `templates/provider_adapters.py`: typed order, delivery, review, and refund provider starting shapes.
- `../../../examples/demo_config.toml`: synthetic local demo configuration; not a production config.
- `../../../docs/architecture.md`: current package boundaries and host responsibilities.

## Completion report

Report files created/changed, implemented versus fake/provider-hosted integrations, test command and exact result, security controls, unresolved risks, and production prerequisites. Do not represent the synthetic demo, SQLite checks, or skipped PostgreSQL checks as live-provider or PostgreSQL verification.
