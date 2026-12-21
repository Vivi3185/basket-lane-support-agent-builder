# Synthetic local demonstration

The local demo composes the actual `ConversationController`, Stage 4 `SupportOrchestrator`, Stage 3 `ApprovalWorkflow`, and the existing explicitly test-only fakes. Its synthetic business is configured in `examples/demo_config.toml`; it does not load generated challenge data. The fake refund adapter's execution count stays at zero.

Run from the project root:

```powershell
.\.venv\Scripts\python.exe -m examples.local_demo
.\.venv\Scripts\python.exe -m examples.local_demo --scenario pending
.\.venv\Scripts\python.exe -m examples.local_demo --scenario approved
.\.venv\Scripts\python.exe -m examples.local_demo --scenario rejected
.\.venv\Scripts\python.exe -m examples.local_demo --scenario unsupported
.\.venv\Scripts\python.exe -m examples.local_demo --scenario ownership
.\.venv\Scripts\python.exe -m examples.local_demo --scenario ambiguous
```

The scripted conversation greets the customer, tracks synthetic order `DEMO-1001`, collects a refund request, displays its complete confirmation, and submits only after `yes`. `pending`, `approved`, and `rejected` exercise the Stage 3 workflow; approved/rejected scenarios repeat the identical request in a fresh conversation so Stage 4 returns its authoritative existing record and the conversation layer reports its state. The `unsupported` scenario asks for USD under a CAD-only policy and is clarified without creating review work. The `ownership` scenario gives the fake order to a different subject and confirms that Stage 4 denies tracking before disclosing status; `ambiguous` asks a vague question and receives a clarification prompt.

Expected safety signals:

- Review request appears only after an explicit complete confirmation.
- Ownership and policy decisions still run in Stage 4.
- Staff decision uses the Stage 3 workflow and a separate demo staff principal.
- Every adapter is a test fake; no courier, store, ticketing, identity, LLM, or payment service is contacted.
- `FakeRefundExecutionAdapter.execution_count` remains zero; approval does not itself execute a refund.

The demo is deterministic in its conversation and synthetic data, but approval request UUIDs and timestamps vary. It is not evidence of production identity, persistence, privacy, provider idempotency, or PostgreSQL behavior.
