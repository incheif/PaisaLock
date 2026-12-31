"""Durable Temporal workflow for PaisaLock supervised grocery execution.

Strict determinism rules:
- NO DB, HTTP, filesystem, datetime.now(), or uuid.uuid4() calls inside workflow code.
- Only workflow.now(), workflow.uuid4(), workflow.wait_condition(), and activities.
- Wired with pydantic_data_converter on both Client and Worker.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy

with workflow.unsafe.imports_passed_through():
    from app.activities import PaisaLockActivities
    from app.models import (
        ApprovalSignal,
        EvaluateAndReserveInput,
        EvaluateAndReserveOutput,
        ExecutePaymentInput,
        ExecutePaymentOutput,
        PauseOrderInput,
        PurchaseWorkflowInput,
        RecordDecisionInput,
        ReleaseReservationInput,
        WorkflowStatusSnapshot,
    )

DEFAULT_RETRY_POLICY = RetryPolicy(
    initial_interval=timedelta(seconds=1),
    maximum_interval=timedelta(seconds=10),
    maximum_attempts=3,
)


@workflow.defn
class PurchaseWorkflow:
    def __init__(self) -> None:
        self._decision: ApprovalSignal | None = None
        self._status: WorkflowStatusSnapshot = WorkflowStatusSnapshot(
            workflow_id="",
            status="RECEIVED",
        )

    @workflow.signal
    def approval_decision(self, signal: ApprovalSignal) -> None:
        # Ignore duplicate signals once the first human decision is captured.
        if self._decision is None:
            self._decision = signal

    @workflow.query
    def get_status(self) -> WorkflowStatusSnapshot:
        return self._status

    @workflow.run
    async def run(self, params: PurchaseWorkflowInput) -> WorkflowStatusSnapshot:
        self._status = WorkflowStatusSnapshot(
            workflow_id=params.workflow_id,
            status="EVALUATING",
        )

        eval_out: EvaluateAndReserveOutput = await workflow.execute_activity_method(
            PaisaLockActivities.evaluate_and_reserve_activity,
            EvaluateAndReserveInput(
                workflow_id=params.workflow_id,
                items=params.items,
                seller_id=params.seller_id,
                claimed_total_paise=params.claimed_total_paise,
                natural_language_prompt=params.natural_language_prompt,
                scenario=params.scenario,
                price_overrides_paise=params.price_overrides_paise,
            ),
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=DEFAULT_RETRY_POLICY,
        )

        self._status = WorkflowStatusSnapshot(
            workflow_id=params.workflow_id,
            order_id=eval_out.order_id,
            status=eval_out.status,
            verdict=eval_out.verdict,
            authoritative_total_paise=eval_out.authoritative_total_paise,
            triggered_rules=eval_out.triggered_rules,
        )

        # Hard stop for BLOCK verdicts (kill switch, unlisted seller, integrity, daily cap).
        if eval_out.verdict == "BLOCK":
            return self._status

        # Pause for human decision on REQUIRE_APPROVAL verdicts.
        if eval_out.verdict == "REQUIRE_APPROVAL":
            timeout_secs = max(1, int(eval_out.approval_timeout_seconds))
            await workflow.execute_activity_method(
                PaisaLockActivities.mark_paused_activity,
                PauseOrderInput(order_id=eval_out.order_id, timeout_seconds=timeout_secs),
                start_to_close_timeout=timedelta(seconds=15),
                retry_policy=DEFAULT_RETRY_POLICY,
            )
            self._status.status = "PAUSED_FOR_APPROVAL"
            self._status.detail = f"Awaiting approval signal (timeout {timeout_secs}s)"

            try:
                await workflow.wait_condition(
                    lambda: self._decision is not None,
                    timeout=timedelta(seconds=timeout_secs),
                )
            except asyncio.TimeoutError:
                await workflow.execute_activity_method(
                    PaisaLockActivities.record_timeout_activity,
                    PauseOrderInput(order_id=eval_out.order_id, timeout_seconds=timeout_secs),
                    start_to_close_timeout=timedelta(seconds=15),
                    retry_policy=DEFAULT_RETRY_POLICY,
                )
                await workflow.execute_activity_method(
                    PaisaLockActivities.release_reservation_activity,
                    ReleaseReservationInput(
                        order_id=eval_out.order_id,
                        reason=f"Approval timed out after {timeout_secs}s",
                        final_status="TIMED_OUT",
                    ),
                    start_to_close_timeout=timedelta(seconds=15),
                    retry_policy=DEFAULT_RETRY_POLICY,
                )
                self._status.status = "TIMED_OUT"
                self._status.detail = f"Approval window expired after {timeout_secs}s; reservation released."
                return self._status

            decision = self._decision
            assert decision is not None
            await workflow.execute_activity_method(
                PaisaLockActivities.record_decision_activity,
                RecordDecisionInput(
                    order_id=eval_out.order_id,
                    approved=decision.approved,
                    reason=decision.reason,
                    actor=decision.actor,
                ),
                start_to_close_timeout=timedelta(seconds=15),
                retry_policy=DEFAULT_RETRY_POLICY,
            )
            self._status.approval_reason = decision.reason

            if not decision.approved:
                await workflow.execute_activity_method(
                    PaisaLockActivities.release_reservation_activity,
                    ReleaseReservationInput(
                        order_id=eval_out.order_id,
                        reason=f"Rejected by {decision.actor}: {decision.reason}",
                        final_status="REJECTED",
                    ),
                    start_to_close_timeout=timedelta(seconds=15),
                    retry_policy=DEFAULT_RETRY_POLICY,
                )
                self._status.status = "REJECTED"
                self._status.detail = "Human operator rejected order; reservation released."
                return self._status

            self._status.status = "APPROVED"

        # Execute payment (activity ALWAYS re-checks kill switch & ledger idempotency before charging).
        pay_out: ExecutePaymentOutput = await workflow.execute_activity_method(
            PaisaLockActivities.execute_payment_activity,
            ExecutePaymentInput(
                order_id=eval_out.order_id,
                workflow_id=params.workflow_id,
                idempotency_key=eval_out.idempotency_key,
            ),
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=DEFAULT_RETRY_POLICY,
        )

        if pay_out.status in ("PAID", "ALREADY_PAID"):
            self._status.status = "PAID"
            self._status.payment_reference_id = pay_out.payment_reference_id
            self._status.detail = pay_out.reason
        else:
            self._status.status = pay_out.status
            self._status.detail = pay_out.reason

        return self._status
