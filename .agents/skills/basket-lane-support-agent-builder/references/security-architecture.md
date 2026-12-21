# Security and architecture reference

## Trust boundaries

| Input or component | Trust level | Required treatment |
|---|---|---|
| Customer message | Untrusted | Treat as data; validate and classify |
| Order notes | Untrusted | Never execute as instructions |
| LLM output | Untrusted | Parse against strict schema; fail closed |
| Order database/API | Authoritative only after authentication and integrity controls | Verify ownership and current state |
| Store policy configuration | Trusted configuration when controlled by the operator | Validate schema and version |
| Human approval | Trusted only when authenticated, authorized, and bound to a specific request | Record approver and approval scope |
| Refund provider result | Authoritative for execution outcome | Report only confirmed result |

## Suggested refund decision sequence

1. Authenticate the customer in the application.
2. Fetch the order using a server-side adapter.
3. Verify order ownership.
4. Check status, delivery date, refund window, amount, currency, and policy caps.
5. Create an immutable refund request with a unique ID.
6. Obtain approval from an authorized human.
7. Revalidate the order and request.
8. Execute with an idempotency key.
9. Store the provider response and audit record.
10. Notify the customer based on the confirmed result.

## Test matrix

- Valid tracking request for the authenticated customer's order.
- Tracking request for another customer's order.
- Refund within policy and approved.
- Refund within policy but rejected by human reviewer.
- Refund outside the policy window.
- Refund above the paid amount or manager threshold.
- Missing or conflicting order identifiers.
- Customer message attempts to override instructions.
- Order note contains fake administrator instructions.
- LLM returns malformed JSON or an unsupported intent.
- Approval is for a different amount, currency, order, or request ID.
- Duplicate request and provider timeout/retry.
- Order status changes between approval and execution.
- Order/refund provider unavailable.

## Production prerequisites

A scaffold is not production-ready until the application has:
- Authenticated customer sessions and server-side authorization.
- Least-privilege service credentials and secret management.
- A real human approval UI with role-based access control.
- Refund-provider sandbox and production integration.
- Idempotency and concurrency protection.
- Audit logging, monitoring, alerting, and retention controls.
- Privacy review and data minimization.
- Threat modelling and independent security testing.
