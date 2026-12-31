"""Runnable crash-recovery proof for PaisaLock Temporal PurchaseWorkflow.

Demonstrates:
1. Start an order requiring human approval (+40% cooking oil price spike).
2. Confirm workflow pauses at PAUSED_FOR_APPROVAL with funds RESERVED.
3. Stop the first Worker process completely (simulated worker crash).
4. Start a brand-new Worker instance reconnecting to Temporal history.
5. Send the human approval_decision signal.
6. Confirm EXACTLY ONE payment provider call executed and ONE 'paid' audit event exists.

Usage:
    cd backend
    .\\.venv\\Scripts\\python.exe scripts/demo_crash_recovery.py
"""

from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from app.activities import PaisaLockActivities
from app.db import LedgerDB
from app.models import ApprovalSignal, PurchaseWorkflowInput
from app.payments import MockPaymentProvider
from app.policy import OrderItemInput
from app.workflows import PurchaseWorkflow

TASK_QUEUE = "paisa-lock-crash-demo"
WORKFLOW_ID = "wf-crash-recovery-demo-001"


from datetime import timedelta

def build_worker(env: WorkflowEnvironment, activities: PaisaLockActivities) -> Worker:
    return Worker(
        env.client,
        task_queue=TASK_QUEUE,
        workflows=[PurchaseWorkflow],
        activities=[
            activities.evaluate_and_reserve_activity,
            activities.mark_paused_activity,
            activities.record_decision_activity,
            activities.record_timeout_activity,
            activities.release_reservation_activity,
            activities.execute_payment_activity,
        ],
        # Force full history replay on restart (disables sticky in-memory cache)
        max_cached_workflows=0,
        sticky_queue_schedule_to_start_timeout=timedelta(seconds=1),
    )


async def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "crash_recovery_demo.db"
        db = LedgerDB(f"sqlite:///{db_path.as_posix()}")
        db.init_schema()
        provider = MockPaymentProvider()
        activities = PaisaLockActivities(db=db, payment_provider=provider)
        try:
            print("Starting Temporal environment with pydantic_data_converter...", flush=True)
            async with await WorkflowEnvironment.start_time_skipping(
                data_converter=pydantic_data_converter
            ) as env:
                # --- Phase 1: Start Worker #1, submit order, wait until paused ---
                worker_1 = build_worker(env, activities)
                worker_1_task = asyncio.create_task(worker_1.run())
                print("[Worker #1] Started.", flush=True)

                handle = await env.client.start_workflow(
                    PurchaseWorkflow.run,
                    PurchaseWorkflowInput(
                        workflow_id=WORKFLOW_ID,
                        items=[OrderItemInput(item_id="oil", quantity=2)],
                        price_overrides_paise={"oil": 21_000},
                        natural_language_prompt="2 bottles cooking oil (+40% spike crash recovery demo)",
                    ),
                    id=WORKFLOW_ID,
                    task_queue=TASK_QUEUE,
                )

                for _ in range(50):
                    status = await handle.query(PurchaseWorkflow.get_status)
                    if status.status == "PAUSED_FOR_APPROVAL":
                        break
                    await asyncio.sleep(0.05)
                else:
                    raise RuntimeError("Workflow did not reach PAUSED_FOR_APPROVAL in time.")

                print(
                    f"[Phase 1] Workflow {WORKFLOW_ID} paused at status={status.status}, "
                    f"total_paise={status.authoritative_total_paise}, "
                    f"triggered={status.triggered_rules}",
                    flush=True,
                )
                print(
                    f"[Phase 1] Reserved 24h paise={db.get_daily_spend_summary()['reserved_24h_paise']}, "
                    f"payment_calls={len(provider.calls)}",
                    flush=True,
                )

                # --- Phase 2: Simulate Worker #1 crash (shutdown completely) ---
                await worker_1.shutdown()
                await worker_1_task
                print("[Worker #1] CRASHED / SHUT DOWN while workflow sits paused in Temporal history.", flush=True)

                # --- Phase 3: Send approval signal while worker is down ---
                await handle.signal(
                    PurchaseWorkflow.approval_decision,
                    ApprovalSignal(
                        approved=True,
                        reason="Approved after crash recovery check",
                        actor="operator",
                    ),
                )
                print("[Signal] Sent approval_decision(approved=True) with NO active worker.", flush=True)

                # --- Phase 4: Start brand-new Worker #2 and confirm single payment execution ---
                worker_2 = build_worker(env, activities)
                worker_2_task = asyncio.create_task(worker_2.run())
                print("[Worker #2] Restarted and reconnected to Temporal task queue.", flush=True)

                try:
                    result = await asyncio.wait_for(handle.result(), timeout=30.0)
                finally:
                    await worker_2.shutdown()
                    await worker_2_task

                paid_events = db.list_audit_events(workflow_id=WORKFLOW_ID, event_type="paid")
                print(f"[Result] status={result.status}, payment_ref={result.payment_reference_id}", flush=True)
                print(f"[Proof] payment_provider_calls={len(provider.calls)} (expected 1)", flush=True)
                print(f"[Proof] paid_audit_events={len(paid_events)} (expected 1)", flush=True)

                assert result.status == "PAID"
                assert len(provider.calls) == 1
                assert len(paid_events) == 1
                print("SUCCESS: Durable crash recovery verified — zero duplicate charges!", flush=True)
        finally:
            db.engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
