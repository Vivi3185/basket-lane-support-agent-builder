# Basket Lane Support Agent Builder Skill

This folder contains a compatible agent skill (`SKILL.md`) and reusable business configuration and provider-adapter templates. The skill helps developers adapt the provider-neutral `basket_lane_builder` package to the actual contracts and policies of different businesses; it does not assume AZ4C-specific rules or sample data.

## Install and use

For a compatible coding agent, keep or copy this folder beneath the repository's `.agents/skills/` directory or that agent's user-level skill directory, then refresh its skill discovery. Installation and discovery conventions depend on the host agent. The folder is prompt-and-template guidance, not an installed service or Python provider.

Ask the agent to inspect the target project and configure or scaffold a support agent for a named business. Give it non-secret API shapes and policy requirements; never provide production credentials or real customer records.

For the source project's local setup, see [installation](../../../docs/installation.md). For the synthetic workflow, see [demo walkthrough](../../../docs/demo.md). For business settings and adapter contracts, see [configuration](../../../docs/configuration.md).

## Templates

- `templates/business-policy.toml` — generic synthetic policy and host adapter-binding example.
- `templates/provider_adapters.py` — typed incomplete adapter shapes, with no live calls.

## Safety and limits

Authentication, current staff authorization, ownership data, real providers, secret management, privacy filtering, durable transactions, provider-side idempotency, outbox delivery, retention, and deployment operations remain host responsibilities or future integrations. The sample fakes do not execute refunds. PostgreSQL coverage is not established unless the opt-in disposable PostgreSQL tests have actually run.
