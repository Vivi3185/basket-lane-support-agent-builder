# Builder architecture

The reusable package is a set of provider-neutral contracts and safety boundaries. A host application composes implementations for one business; the core does not choose a store, identity system, ticketing product, LLM, or payment provider.

```text
Host API and authenticated request context
                 |
        ConversationController (Stage 5)
          | tracking / refund review only
          v
     SupportOrchestrator (Stage 4)
      | identity + owned order + current policy
      | deterministic refund evaluation
      | Stage 3 approval workflow + human review port
      | separately gated execution/reconciliation port
      v
Host-provided adapters and persistence
```

`ConversationController` receives a trusted `CustomerIdentity` from the host. Its narrow `ConversationBusinessOperations` port contains tracking and refund-intake methods, but no refund execution method. Deterministic parsers collect order, amount, currency, and reason; the optional LLM can suggest intent only. Business facts in customer responses come from verified Stage 4 results and fixed templates.

`SupportOrchestrator` checks order ownership using the host identity and authoritative repository, evaluates refunds through the Stage 2 policy evaluator, then creates an approval request through the authoritative Stage 3 workflow. Actual execution has a separate Stage 4 API, uses the approved immutable request, stable idempotency, revalidation, and reconciliation. The local conversation demo intentionally never invokes execution.

The API package is a host-composition shell. It does not implement authentication. The Stage 6.3 schema and Stage 6.4 repositories are optional infrastructure; core imports do not require PostgreSQL. Durable repositories require host-supplied tenant identity mapping and payload protection, and durable approval writes require the documented shared unit of work.

## Security ownership

The host owns authentication, tenant resolution, current staff permissions, secrets, sensitive-data minimization, adapter timeouts, persistent retention/deletion, and provider credentials. Providers must enforce atomic idempotency and order revision checks for real refund execution. No production security guarantee follows from using the in-memory demo fakes.
