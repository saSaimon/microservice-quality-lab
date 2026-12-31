# Synthetic HTTP application contract

All default services bind loopback unless explicitly launched as separate containers on the private learning network. All records and auth headers are fictional. Never aim tests at external targets.

## Gateway

- GET /health: 200 HEALTHY (local process).
- GET /ready: 200 READY only if order and inventory dependencies respond; 503 NOT_READY otherwise.
- Authorization Bearer alpha-manager, alpha-viewer, beta-manager, beta-viewer. Invalid/missing → 401 UNAUTHENTICATED. Viewer write → 403 MANAGER_REQUIRED.
- GET /orders: only tenant-owned items.
- GET /orders/{id}: tenant order details (200) or 404 NOT_FOUND (missing/foreign).
- POST /orders: JSON sku, integer quantity 1–10, nonblank customer ≤80 characters, Idempotency-Key nonblank ≤128 chars. Valid known SKU + available stock → 201 order processing. Identical key+payload replay → 200 same ID/current state. Changed payload → 409 KEY_CONFLICT. Invalid body/key → 400 INVALID_REQUEST; unavailable SKU → 404 UNKNOWN_SKU; exhausted stock → 409 OUT_OF_STOCK.
- POST /orders/{id}/cancel: exact boolean confirmed true. Missing/false or wrong type → 400 CONFIRMATION_REQUIRED; owner cancellation releases inventory and updates order to cancelled; repeated cancellation is idempotent. Foreign/missing → 404 NOT_FOUND.

## Internal order/inventory

Order owns order and idempotency records. Inventory owns stock and reservation state. Internal fixture header X-Lab-Internal must match fictional-local-only; missing/wrong → 403 INTERNAL_ONLY. Order also requires tenant header from trusted gateway fixture.

Inventory GET /stock/{sku} returns initial/available. GET /reservations/{order-id} returns tenant/SKU/qty/state or 404. POST /reserve atomically decrements stock and creates/reopens a reservation; exact replay returns RESERVED without another decrement. POST /reservations/{id}/release restores stock once and retains released reservation for audit/retry.

## Controlled failures

X-Lab-Fault is an explicitly synthetic test injection header. It is not a production interface.

- inventory_failure: 503 before reservation; no write.
- inventory_timeout_before: delayed failure before reservation; no write.
- inventory_ambiguous / inventory_timeout_after: reserve actually commits followed by error/timeout. Order coordinator checks reservation and releases if present. Returns DEPENDENCY_FAILED only after known compensation.
- order_write_failure: controlled failure after reservation, compensation restores stock; returns ORDER_WRITE_FAILED.
- release_failure: cancellation stops before release; order remains processing; retry can complete.
- RECOVERY_REQUIRED: dependency status cannot be reconciled. Never return confirmed order success in that case.

Mutation modes cross_tenant, skip_compensation, false_success, cancel_without_release are intentionally broken service variants and must be detected by the independent full-state oracle.
