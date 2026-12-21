# Business configuration and adapter wiring

The synthetic example in [`examples/demo_config.toml`](../examples/demo_config.toml) shows the values a business owner can review. `examples/demo_config.py` validates it into the existing `PolicyConfiguration`; this is demo configuration code, not a general runtime configuration service.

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

Use decimal strings for money. Stage 2 enforces positive finite values, currency matching, delivered-order state, refund-window boundary, paid amount and maximum policy amount. Stage 3 human approval remains required by the current workflow; the demo config rejects `human_approval_required = false`. The current `PolicyConfiguration` has a maximum amount and a manager approval limit, but no configurable minimum other than the deterministic requirement that an amount be positive. Do not imply a tiered auto-approval behavior from the manager limit: Stage 4 currently routes an eligible request through human review.

The `[adapters]` values in the demo are explicit `test_fake` markers. A real host composition should bind ports in Python code, not accept arbitrary adapter class names from untrusted configuration. Configuration must not contain credentials. Supply secrets through the host's secret facility or protected environment and do not pass them to the LLM.

## Host integration points

- `CustomerIdentityProvider`: resolve the customer and authenticated principal from trusted host middleware.
- `OrderRepository`: return authoritative order ownership, amount, currency, status, dates, and an optional revision.
- `DeliveryTracker`: return tracking state only after order access is checked.
- `PolicyProvider`: return validated current `PolicyConfiguration`.
- `ApprovalAuthorizer` and `ApprovalStore`: host authorization plus the authoritative Stage 3 workflow.
- `HumanReviewProvider`: publish by approval request ID with provider-side deduplication.
- `RefundExecutionAdapter`: separate execution and query-only reconciliation, with atomic provider idempotency and revision check.
- `AuditSink`, `ConversationStateStore`, and `HumanSupportHandoff`: host persistence and support systems.
- Optional `LLMProvider`: constrained interpretation only. Pair it with a mandatory host `SensitiveDataFilter` and enforce request deadlines in the provider.

See [`templates/provider_adapters.py`](../.agents/skills/basket-lane-support-agent-builder/templates/provider_adapters.py) for typed implementation shapes. Those classes are intentionally incomplete and do not contain network code.
