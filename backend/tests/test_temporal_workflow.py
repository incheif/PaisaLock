"""Durable Temporal workflow tests using pydantic_data_converter and time-skipping env."""

from __future__ import annotations

import asyncio

import pytest
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Replayer, Worker

from app.activities import PaisaLockActivities
from app.db import LedgerDB
from app.models import ApprovalSignal, PurchaseWorkflowInput
from app.payments import MockPaymentProvider
from app.policy import OrderItemInput
from app.workflows import PurchaseWorkflow

TASK_QUEUE = "paisa-lock-test-queue"


def _make_worker(env: WorkflowEnvironment, activities: PaisaLockActivities) -> Worker:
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
    )


async def test_temporal_routine_reorder_and_replay(temp_db: LedgerDB) -> None:
    provider = MockPaymentProvider()
    activities = PaisaLockActivities(db=temp_db, payment_provider=provider)

    async with await WorkflowEnvironment.start_time_skipping(
        data_converter=pydantic_data_converter
    ) as env:
        async with _make_worker(env, activities):
            result = await env.client.execute_workflow(
                PurchaseWorkflow.run,
                PurchaseWorkflowInput(
                    workflow_id="wf-temp-allow-1",
                    items=[OrderItemInput(item_id="atta", quantity=1)],
                ),
                id="wf-temp-allow-1",
                task_queue=TASK_QUEUE,
            )
            assert result.status == "PAID"
            assert result.verdict == "ALLOW"
            assert len(provider.calls) == 1

            # Verify determinism via Temporal history Replayer
            handle = env.client.get_workflow_handle("wf-temp-allow-1")
            history = await handle.fetch_history()
            replayer = Replayer(
                workflows=[PurchaseWorkflow],
                data_converter=pydantic_data_converter,
            )
            await replayer.replay_workflow(history)


async def test_temporal_approval_signal_executes_once(temp_db: LedgerDB) -> None:
    provider = MockPaymentProvider()
    activities = PaisaLockActivities(db=temp_db, payment_provider=provider)

    async with await WorkflowEnvironment.start_time_skipping(
        data_converter=pydantic_data_converter
    ) as env:
        async with _make_worker(env, activities):
            handle = await env.client.start_workflow(
                PurchaseWorkflow.run,
                PurchaseWorkflowInput(
                    workflow_id="wf-temp-approve-1",
                    items=[OrderItemInput(item_id="oil", quantity=2)],
                    price_overrides_paise={"oil": 21_000},
                ),
                id="wf-temp-approve-1",
                task_queue=TASK_QUEUE,
            )
            # Poll until workflow reaches PAUSED_FOR_APPROVAL
            for _ in range(50):
                status = await handle.query(PurchaseWorkflow.get_status)
                if status.status == "PAUSED_FOR_APPROVAL":
                    break
                await asyncio.sleep(0.05)
            assert status.status == "PAUSED_FOR_APPROVAL"

            # Send duplicate signals — workflow must execute payment EXACTLY ONCE.
            await handle.signal(
                PurchaseWorkflow.approval_decision,
                ApprovalSignal(approved=True, reason="Approved spike for pantry"),
            )
            await handle.signal(
                PurchaseWorkflow.approval_decision,
                ApprovalSignal(approved=True, reason="Duplicate click ignored"),
            )
            result = await handle.result()
            assert result.status == "PAID"
            assert len(provider.calls) == 1

            paid_events = temp_db.list_audit_events(
                workflow_id="wf-temp-approve-1", event_type="paid"
            )
            assert len(paid_events) == 1


async def test_temporal_kill_switch_while_paused_blocks_charge(temp_db: LedgerDB) -> None:
    provider = MockPaymentProvider()
    activities = PaisaLockActivities(db=temp_db, payment_provider=provider)

    async with await WorkflowEnvironment.start_time_skipping(
        data_converter=pydantic_data_converter
    ) as env:
        async with _make_worker(env, activities):
            handle = await env.client.start_workflow(
                PurchaseWorkflow.run,
                PurchaseWorkflowInput(
                    workflow_id="wf-temp-ks-1",
                    items=[OrderItemInput(item_id="oil", quantity=2)],
                    price_overrides_paise={"oil": 21_000},
                ),
                id="wf-temp-ks-1",
                task_queue=TASK_QUEUE,
            )
            for _ in range(50):
                status = await handle.query(PurchaseWorkflow.get_status)
                if status.status == "PAUSED_FOR_APPROVAL":
                    break
                await asyncio.sleep(0.05)
            assert status.status == "PAUSED_FOR_APPROVAL"

            # Flip kill switch ON while workflow sits awaiting human approval
            temp_db.set_kill_switch(True, "Suspicious seller surge")

            await handle.signal(
                PurchaseWorkflow.approval_decision,
                ApprovalSignal(approved=True, reason="Approve before noticing halt"),
            )
            result = await handle.result()
            assert result.status == "BLOCKED_BY_KILL_SWITCH"
            assert len(provider.calls) == 0
            assert temp_db.get_daily_spend_summary()["reserved_24h_paise"] == 0


async def test_temporal_approval_timeout_releases_reservation(temp_db: LedgerDB) -> None:
    temp_db.update_policy(approval_timeout_seconds=10)
    provider = MockPaymentProvider()
    activities = PaisaLockActivities(db=temp_db, payment_provider=provider)

    async with await WorkflowEnvironment.start_time_skipping(
        data_converter=pydantic_data_converter
    ) as env:
        async with _make_worker(env, activities):
            result = await env.client.execute_workflow(
                PurchaseWorkflow.run,
                PurchaseWorkflowInput(
                    workflow_id="wf-temp-timeout-1",
                    items=[OrderItemInput(item_id="oil", quantity=2)],
                    price_overrides_paise={"oil": 21_000},
                ),
                id="wf-temp-timeout-1",
                task_queue=TASK_QUEUE,
            )
            assert result.status == "TIMED_OUT"
            assert len(provider.calls) == 0
            assert temp_db.get_daily_spend_summary()["reserved_24h_paise"] == 0

            ev_types = {
                e["event_type"]
                for e in temp_db.list_audit_events(workflow_id="wf-temp-timeout-1")
            }
            assert "timed_out" in ev_types
            assert "reservation_released" in ev_types
