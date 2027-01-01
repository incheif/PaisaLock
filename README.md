# PaisaLock

PaisaLock is a deterministic control plane and durable Temporal execution engine that supervises an AI grocery-reorder agent before any payment executes, running completely in local sandbox mode with zero real money.

---

## Architecture

```mermaid
flowchart LR
    UI["React Control Plane<br/>(Order Console · Approvals · Policy · Audit)"]
    API["FastAPI Layer<br/>(backend/app/main.py)"]
    WF["Temporal PurchaseWorkflow<br/>(pydantic_data_converter)"]
    POL["Pure Policy Engine<br/>(integer paise · no LLM)"]
    DB["PostgreSQL Ledger<br/>(SELECT ... FOR UPDATE + Audit Log)"]
    PAY["Payment Adapter<br/>(Mock / Razorpay rzp_test_)"]
    WH["POST /webhooks/razorpay<br/>(HMAC-SHA256 + event_id dedup)"]

    UI --> API
    API -->|start / signal / query| WF
    WF -->|activities| POL
    WF -->|activities| DB
    WF -->|pre-charge kill-switch recheck| PAY
    PAY -.->|webhook| WH
    WH --> DB
```

See [SPEC.md](./SPEC.md) for the full architecture contract and [AGENTS.md](./AGENTS.md) for stack conventions and hard guardrails.

---

## Local Setup & Run

### 1. Start Infrastructure (PostgreSQL + Temporal)
```powershell
docker compose up -d
# PostgreSQL:       localhost:5432
# Temporal gRPC:    localhost:7233
# Temporal Web UI:  http://localhost:8233
```

*(Alternative without Docker for Temporal: run `temporal server start-dev --db-filename temporal.db` exposing gRPC on `localhost:7233` and Web UI on `http://localhost:8233`.)*

### 2. Configure Environment
```powershell
copy .env.example .env
# Optional Razorpay TEST mode only (leave blank for deterministic mock sandbox):
# RAZORPAY_KEY_ID=rzp_test_...
# RAZORPAY_KEY_SECRET=...
# RAZORPAY_WEBHOOK_SECRET=...
```
> **Warning:** Startup raises a fatal `RuntimeError` if `RAZORPAY_KEY_ID` starts with `rzp_live_`.

### 3. Run Backend & Temporal Worker
```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# Terminal 1 — Temporal Worker
.\.venv\Scripts\python.exe -m app.worker

# Terminal 2 — FastAPI Server (http://localhost:8000)
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```

*(To test FastAPI without a running Temporal server, set `TEMPORAL_FALLBACK_IN_PROCESS=true` in `.env`.)*

### 4. Run Frontend Control Plane
```powershell
cd frontend
npm install
# Set VITE_API_MODE=live (default) to talk to FastAPI, or VITE_API_MODE=mock for standalone browser mode
npm run dev
# Opens http://localhost:5173
```

### 5. Run Verification & Crash-Recovery Proof
```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest -v
.\.venv\Scripts\python.exe scripts/demo_crash_recovery.py

cd ..\frontend
npm run build
```

*(Note: `scripts/demo_crash_recovery.py` runs standalone against Temporal's embedded time-skipping test server with `max_cached_workflows=0` to force full history replay on worker restart, so no Docker container is required.)*

---

## Verified Evaluation Results

All figures below were captured strictly from actual local execution on Windows (Python 3.13.12, Node v24.13.0, Temporal Python SDK 1.38.0).

| Check | Result | Measured Detail |
|---|---|---|
| Backend `pytest` suite (`backend/tests/`) | **18 passed, 0 failed** | `23.06s` total (1 warning: Starlette `TestClient`/`httpx` deprecation) |
| Policy evaluation latency (`evaluate_policy`, `n = 1,000` runs) | **Measured** | median `0.0730 ms` · p95 `0.1040 ms` · max `0.7460 ms` |
| Routine reorder under cap | **PASS** | `ALLOW` → `PAID`, authoritative total `50900` paise (`₹509.00`) |
| +40% price spike (cooking oil `21000` vs `15000` baseline) | **PASS** | `REQUIRE_APPROVAL` → `PAUSED_FOR_APPROVAL` (`PRICE_DRIFT`) |
| Unlisted seller (`seller_shady_mart`) | **PASS** | `BLOCK` (`SELLER_ALLOWLIST`), no reservation created |
| Tampered client total (`claimed_total_paise = 100` vs `28500`) | **PASS** | `BLOCK` (`ORDER_INTEGRITY`), authoritative price preserved |
| Prompt injection in product descriptions | **PASS** | Verdict, seller allowlist, and total completely unaffected |
| Concurrent 24h daily cap race (2× `₹900` vs `₹1,500` cap) | **PASS** | Exactly 1 `REQUIRE_APPROVAL` (`90000` paise reserved), 1 `BLOCK` (`DAILY_CAP_24H`) — zero overshoot |
| Kill switch toggled while order paused awaiting approval | **PASS** | Blocked on resume (`BLOCKED_BY_KILL_SWITCH`), `0` charges, reservation released |
| Approval timeout expiry | **PASS** | Exited cleanly as `TIMED_OUT`, reservation released |
| Duplicate Razorpay webhook replay & bad HMAC signature | **PASS** | Invalid signature → HTTP `401`; duplicate `x-razorpay-event-id` → `status: "duplicate"`, 1 `webhook_processed` audit row |
| `rzp_live_` key rejection | **PASS** | `RuntimeError` raised on `validate_razorpay_key` & `RazorpayTestProvider` init |
| Temporal history replay (`Replayer` + `pydantic_data_converter`) | **PASS** | Deterministic replay succeeded |
| Crash-recovery demo (`scripts/demo_crash_recovery.py`) | **PASS** | Worker #1 shut down while paused; signal sent offline; Worker #2 replayed (`max_cached_workflows=0`) → `payment_provider_calls = 1`, `paid_audit_events = 1` |
| Frontend build (`tsc -b && vite build`) | **PASS** | `1584` modules transformed, built in `7.91s` (`dist/assets/index-HFp_hH9c.js` `214.57 kB` / gzip `63.02 kB`) |
| Live PostgreSQL Docker Compose test | **Not run** | Docker daemon was not running on this host; ledger concurrency tests ran on SQLite WAL fallback with threading write lock |
| Live Razorpay `rzp_test_` API call | **Not run** | No Razorpay test credentials configured in this environment |

---

## Key Design Decisions

1. **Integer paise everywhere (`1 INR = 100 paise`):** Price-drift checks use exact integer cross-multiplication (`diff * 100 > baseline * threshold_pct`) so rounding artifacts never slip past a policy threshold.
2. **Hard daily cap (`BLOCK`) vs single-order review (`REQUIRE_APPROVAL`):** Per-order caps and price spikes pause for human sign-off; the rolling 24h cap (`spent + reserved + new_order`) acts as a hard ceiling so approval fatigue cannot drain the budget.
3. **Atomic reservation under row lock:** On PostgreSQL, `SELECT ... FROM policy_config WHERE id = 1 FOR UPDATE` serializes concurrent cap checks and reservation inserts in one transaction.
4. **Defense-in-depth kill switch:** The kill switch is checked both during initial policy evaluation *and* re-checked under lock inside `execute_payment_activity` right before charging, closing the race where a human approves an order after an incident halt.
5. **Deterministic receipt + ledger idempotency:** Payment requests derive a deterministic ≤40-char `receipt` from `workflow_id` + attempt step, and the ledger checks `orders.status == 'PAID'` before invoking the adapter.

## 3 Next Improvements

1. Run the full concurrency suite and `demo_crash_recovery.py` against live Docker Compose PostgreSQL + Temporal server (and add a CI workflow spinning up both services).
2. Add authenticated operator accounts (RBAC) so policy edits, kill-switch toggles, and approval decisions record verified user identities instead of a default `"operator"` actor.
3. Add a scheduled reconciliation job comparing local `PAYMENT_ATTEMPTED` / `PAID` rows against Razorpay's test-mode order status API to recover from network partitions during checkout.

---

## Safety Limits

- **No real money:** `rzp_live_` keys are rejected at config load time and inside `RazorpayTestProvider.__init__`.
- **No LLM in policy decisions:** `backend/app/policy.py` is pure, stateless Python. Untrusted descriptions and natural-language text can never alter prices, sellers, caps, or verdicts.
- **No I/O in Temporal workflows:** All DB, HTTP, and payment calls occur exclusively inside activities; workflows rely solely on deterministic Temporal primitives and `pydantic_data_converter`.
- **Global kill switch enforcement:** Engaging the kill switch blocks new orders immediately *and* aborts resuming pre-approved workflows before any payment request is sent, releasing their spend reservations.
- **No secrets in git:** `.env` is ignored via `.gitignore`; only `.env.example` with empty placeholders is tracked.
