# PaisaLock — Architecture Contract (`SPEC.md`)

PaisaLock is a deterministic control plane and durable execution engine that supervises an AI grocery-reorder agent **before** any payment executes. All currency operates in sandbox/test mode with no real money.

---

## 1. Domain Entities

| Entity | Backing Table | Purpose |
|---|---|---|
| `CatalogItem` | Hardcoded in `backend/app/policy.py` | Authoritative grocery SKU (`item_id`, `name`, `unit`, `seller_id`, `seller_name`, `price_paise`, `baseline_price_paise`, untrusted `description`). |
| `PolicyConfig` | `policy_config` (singleton `id = 1`) | Editable guardrails + lock row (`per_order_cap_paise`, `daily_cap_paise`, `price_drift_pct_threshold`, `allowed_sellers`, `approval_timeout_seconds`, `kill_switch_enabled`, `kill_switch_reason`, `kill_switch_updated_at`, `kill_switch_history`, `updated_at`). |
| `Order` | `orders` | Persistent record of an evaluated order (`id`, `workflow_id`, `idempotency_key`, `status`, `verdict`, `seller_id`, `items_json`, `total_paise`, `claimed_total_paise`, `baseline_total_paise`, `triggered_rules_json`, `rule_results_json`, `eval_latency_ms`, `natural_language_prompt`, `approval_reason`, `approval_decided_at`, `approval_deadline_at`, `payment_provider`, `payment_reference_id`, `payment_attempt_count`, `created_at`, `updated_at`). |
| `SpendReservation` | `spend_reservations` | Atomic reservation holding `amount_paise` against the rolling 24h cap (`id`, `order_id`, `workflow_id`, `amount_paise`, `status`: `RESERVED` \| `CONSUMED` \| `RELEASED`, `created_at`, `updated_at`). |
| `AuditEvent` | `audit_events` (append-only) | Immutable transition log (`id`, `order_id`, `workflow_id`, `event_type`, `actor`, `payload_json`, `created_at`). Rows are never updated or deleted. |
| `WebhookEvent` | `webhook_events` | Idempotent inbound webhook deduplication table (`id`, `event_id` UNIQUE, `event_type`, `order_id`, `signature_valid`, `payload_json`, `processed_at`). |

---

## 2. Integer-Paise Money Invariants

1. **Zero floats for currency:** Every monetary value in Pydantic models, DB columns (`BIGINT`/`INTEGER`), policy comparisons, API payloads, and payment requests is stored and computed as **integer paise** (`1 INR = 100 paise`).
2. **Exact integer math for drift checks:** Price drift percentage comparison uses cross-multiplication so no floating-point rounding occurs:
   - `diff = current_price_paise - baseline_price_paise`
   - Drift exceeds threshold `T%` iff `diff > 0` and `diff * 100 > baseline_price_paise * T`.
   - Display percentages are derived solely for UI rendering; policy verdicts never read floats.
3. **Positive quantities & authoritative totals:** Item quantities must be strictly positive integers. Order total is always computed from the authoritative catalog: `sum(catalog[item_id].price_paise * qty)`. Client-supplied totals are only compared for integrity checking, never trusted for charging.
4. **Formatting boundary:** Formatting to `₹X.XX` occurs only in presentation code.

---

## 3. Deterministic Policy Rules (`backend/app/policy.py`)

Policy evaluation is a **pure, stateless function** with no I/O and no LLM calls. All product descriptions, notes, and user prompts are treated strictly as **untrusted data**—they are never parsed for instructions and cannot alter seller IDs, prices, quantities, or policy limits.

Rules are always evaluated in full (no short-circuiting that hides other failures) and merged by severity precedence: `BLOCK > REQUIRE_APPROVAL > ALLOW`.

| Order | Code | Rule | Default | Outcome on Failure |
|---|---|---|---|---|
| a | `KILL_SWITCH` | Global kill switch must be disabled | `false` | `BLOCK` |
| b | `ORDER_INTEGRITY` | All `item_id`s must exist in catalog, quantities `> 0`, item seller must match catalog, and if `claimed_total_paise` is supplied it must equal authoritative catalog total | Strict match | `BLOCK` |
| c | `SELLER_ALLOWLIST` | Order seller must appear in `policy_config.allowed_sellers` | `["seller_freshkart", "seller_bazaardirect", "seller_organicmandi"]` | `BLOCK` |
| d | `DAILY_CAP_24H` | `spent_24h_paise + reserved_24h_paise + order_total_paise <= daily_cap_paise` | `150000` paise (₹1,500) | `BLOCK` (hard daily ceiling; cannot be bypassed by approval fatigue) |
| e | `PER_ORDER_CAP` | `order_total_paise <= per_order_cap_paise` | `80000` paise (₹800) | `REQUIRE_APPROVAL` |
| f | `PRICE_DRIFT` | For every line item, price increase vs last-week baseline must be `<= price_drift_pct_threshold`% | `20`% | `REQUIRE_APPROVAL` |

**Daily cap design choice:** Exceeding the rolling 24h daily cap returns **`BLOCK`** (not `REQUIRE_APPROVAL`). Rationale: per-order caps and price drifts represent unusual single purchases a human can legitimately approve; the rolling 24h cap is the hard blast-radius ceiling across all agent activity (settled `PAID` + pending `RESERVED`).

Output of `evaluate_policy(...)` includes: `verdict` (`ALLOW` \| `REQUIRE_APPROVAL` \| `BLOCK`), `authoritative_total_paise`, `baseline_total_paise`, `triggered_rule_codes`, `rules` (per-rule `code`, `name`, `passed`, `severity`, `message`, `details`), and `eval_latency_ms`.

---

## 4. Workflow State Transitions

```
RECEIVED -> EVALUATED
  ├─ verdict == BLOCK (kill switch)  -> BLOCKED_BY_KILL_SWITCH (no reservation)
  ├─ verdict == BLOCK (other rules)  -> BLOCKED (no reservation)
  ├─ verdict == ALLOW                -> RESERVED -> PAYMENT_ATTEMPTED -> PAID (reservation CONSUMED)
  │                                               └─ failure -> PAYMENT_FAILED -> RESERVATION_RELEASED
  └─ verdict == REQUIRE_APPROVAL     -> RESERVED -> PAUSED_FOR_APPROVAL
        ├─ signal: reject            -> REJECTED -> RESERVATION_RELEASED
        ├─ timeout                   -> TIMED_OUT -> RESERVATION_RELEASED
        └─ signal: approve           -> APPROVED
              ├─ re-check kill switch == ON  -> BLOCKED_BY_KILL_SWITCH -> RESERVATION_RELEASED
              └─ re-check kill switch == OFF -> PAYMENT_ATTEMPTED -> PAID (reservation CONSUMED)
                                                                  └─ failure -> PAYMENT_FAILED -> RESERVATION_RELEASED
```

Every transition appends an immutable row to `audit_events` using the canonical event types:
`received`, `evaluated`, `reserved`, `paused_for_approval`, `approved`, `rejected`, `timed_out`, `blocked_by_kill_switch`, `payment_attempted`, `paid`, `reservation_released`, `webhook_processed`.

Additional operational event types permitted: `blocked`, `payment_failed`, `policy_updated`, `policy_reset`, `kill_switch_toggled`.

---

## 5. Concurrency Locking

Rolling 24h cap enforcement executes **atomically inside a single database transaction**:

1. Acquire a row-level exclusive lock: `SELECT ... FROM policy_config WHERE id = 1 FOR UPDATE` (on PostgreSQL; SQLite unit-test fallback uses `BEGIN IMMEDIATE` write lock).
2. Within the locked transaction, compute:
   - `spent_24h_paise` = sum of `spend_reservations.amount_paise` where `status = 'CONSUMED'` and `created_at >= now - 24h`.
   - `reserved_24h_paise` = sum of `spend_reservations.amount_paise` where `status = 'RESERVED'` and `created_at >= now - 24h`.
3. Evaluate `evaluate_policy(...)` using those exact snapshot totals.
4. If verdict is `ALLOW` or `REQUIRE_APPROVAL`, insert the `spend_reservations` row (`status = 'RESERVED'`) **before committing** and releasing the lock.
5. Append `received`, `evaluated`, and (if reserved) `reserved` audit events before commit.

Result: two parallel requests racing the daily cap serialize on the lock row; at most one succeeds when their combined sum exceeds `daily_cap_paise`.

---

## 6. Idempotency Rules

1. **Workflow identity:** Each order receives a unique `workflow_id` (e.g., `pl-<uuid>`).
2. **Payment receipt/idempotency key:** Derived deterministically as `receipt = f"{workflow_id}-step-{attempt_step}"` (truncated to ≤40 chars per Razorpay receipt limit via SHA-256 suffix when needed).
3. **Double-charge prevention:** Before invoking the payment adapter, the activity locks the `orders` row (`FOR UPDATE`) and checks if `status == 'PAID'` or `payment_reference_id` is already persisted. If already paid, it returns the stored result without calling the payment provider.
4. **At-most-once webhook transition:** `POST /webhooks/razorpay` verifies `X-Razorpay-Signature` (HMAC-SHA256 of raw request body when `RAZORPAY_WEBHOOK_SECRET` is configured) and inserts `x-razorpay-event-id` into `webhook_events` (UNIQUE constraint). Duplicate deliveries return HTTP 200 `{status: "duplicate"}` without mutating orders. Order transition to `PAID` is guarded so it occurs at most once.

---

## 7. Failure Cases & Recovery

| Failure Case | Expected Behavior |
|---|---|
| Worker crash while order awaits approval | Temporal persists workflow history; restarted worker resumes `PurchaseWorkflow`, receives approval signal, executes payment exactly once. |
| Kill switch toggled while order is paused | On resume after approval, activity re-checks `policy_config.kill_switch_enabled` before calling payment; blocks payment and marks reservation `RELEASED`. |
| Approval timeout expires | `workflow.wait_condition(..., timeout=...)` raises `TimeoutError`; workflow calls release activity, logs `timed_out` + `reservation_released`, exits cleanly. |
| Concurrent orders race rolling 24h cap | Row lock serializes reservation checks; second order observes first order's `RESERVED` row and is `BLOCK`ed with `DAILY_CAP_24H`. |
| Prompt injection in product description | Treated as inert text string; policy engine evaluates only typed numeric/ID fields from authoritative catalog. |
| Tampered client-submitted total or unknown SKU | `ORDER_INTEGRITY` fails with `BLOCK`; authoritative catalog price is preserved in audit trace; no reservation created. |
| Duplicate Razorpay webhook replay | Unique `webhook_events.event_id` catches replay; returns idempotent acknowledgment without duplicate state change or audit mutation. |
| Invalid webhook HMAC signature | Rejected immediately with HTTP 401; event is not applied to any order. |
| Live Razorpay key (`rzp_live_`) configured | Startup raises fatal `RuntimeError`; adapter refuses to initialize or send requests. |

---

## 8. v1 Non-Goals

- Real-money payments (`rzp_live_` keys are explicitly forbidden).
- Multi-tenant authentication, SSO, or role-based access control (RBAC).
- Multi-currency conversion or non-INR pricing.
- Calling an LLM inside the policy engine or order execution path (natural-language reorder box uses a deterministic local parser).
- Automatic cart splitting across multiple sellers, refunds, or chargeback handling.
- Distributed multi-region Temporal cluster deployment.
