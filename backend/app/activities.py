"""Temporal activities performing all I/O (database, ledger locking, payments, audit logging)."""

from __future__ import annotations

from temporalio import activity

from app.db import LedgerDB
from app.models import (
    EvaluateAndReserveInput,
    EvaluateAndReserveOutput,
    ExecutePaymentInput,
    ExecutePaymentOutput,
    PauseOrderInput,
    RecordDecisionInput,
    ReleaseReservationInput,
)
from app.payments import PaymentChargeRequest, PaymentProvider
from app.policy import OrderEvaluationInput


class PaisaLockActivities:
    def __init__(self, db: LedgerDB, payment_provider: PaymentProvider) -> None:
        self.db = db
        self.payment_provider = payment_provider

    @activity.defn
    async def evaluate_and_reserve_activity(
        self, payload: EvaluateAndReserveInput
    ) -> EvaluateAndReserveOutput:
        order_input = OrderEvaluationInput(
            items=payload.items,
            seller_id=payload.seller_id,
            claimed_total_paise=payload.claimed_total_paise,
            natural_language_prompt=payload.natural_language_prompt,
        )
        order_dict, evaluation, timeout_seconds = self.db.evaluate_and_reserve_atomic(
            workflow_id=payload.workflow_id,
            order_input=order_input,
            scenario=payload.scenario,
            price_overrides_paise=payload.price_overrides_paise,
        )
        return EvaluateAndReserveOutput(
            order_id=order_dict["id"],
            workflow_id=order_dict["workflow_id"],
            idempotency_key=order_dict["idempotency_key"],
            status=order_dict["status"],
            verdict=evaluation.verdict.value,
            authoritative_total_paise=evaluation.authoritative_total_paise,
            triggered_rules=evaluation.triggered_rule_codes,
            approval_timeout_seconds=timeout_seconds,
        )

    @activity.defn
    async def mark_paused_activity(self, payload: PauseOrderInput) -> str:
        order = self.db.mark_paused_for_approval(payload.order_id, payload.timeout_seconds)
        return str(order["status"])

    @activity.defn
    async def record_decision_activity(self, payload: RecordDecisionInput) -> str:
        order = self.db.record_approval_decision(
            payload.order_id,
            approved=payload.approved,
            reason=payload.reason,
            actor=payload.actor,
        )
        return str(order["status"])

    @activity.defn
    async def record_timeout_activity(self, payload: PauseOrderInput) -> str:
        order = self.db.record_timeout(payload.order_id, payload.timeout_seconds)
        return str(order["status"])

    @activity.defn
    async def release_reservation_activity(self, payload: ReleaseReservationInput) -> str:
        order = self.db.release_reservation(
            payload.order_id,
            reason=payload.reason,
            final_status=payload.final_status,
        )
        return str(order["status"])

    @activity.defn
    async def execute_payment_activity(
        self, payload: ExecutePaymentInput
    ) -> ExecutePaymentOutput:
        """Re-check kill switch & local ledger idempotency BEFORE calling payment provider."""
        prep = self.db.prepare_payment_attempt(
            order_id=payload.order_id,
            idempotency_key=payload.idempotency_key,
        )
        action = prep["action"]
        if action == "ALREADY_PAID":
            return ExecutePaymentOutput(
                status="ALREADY_PAID",
                payment_provider=prep.get("payment_provider"),
                payment_reference_id=prep.get("payment_reference_id"),
                reason="Order already marked PAID in ledger; skipped duplicate charge.",
            )
        if action == "BLOCKED_BY_KILL_SWITCH":
            return ExecutePaymentOutput(
                status="BLOCKED_BY_KILL_SWITCH",
                reason=prep.get("reason", "Global kill switch enabled before charge."),
            )

        try:
            charge_result = await self.payment_provider.create_order_payment(
                PaymentChargeRequest(
                    workflow_id=payload.workflow_id,
                    order_id=payload.order_id,
                    amount_paise=int(prep["amount_paise"]),
                    attempt_step=1,
                )
            )
        except Exception as exc:
            self.db.record_payment_failure(payload.order_id, str(exc))
            return ExecutePaymentOutput(
                status="PAYMENT_FAILED",
                reason=str(exc),
            )

        final_order, _ = self.db.finalize_payment_paid(
            payload.order_id,
            provider=charge_result.provider,
            payment_reference_id=charge_result.payment_reference_id,
        )
        return ExecutePaymentOutput(
            status="PAID",
            payment_provider=final_order.get("payment_provider"),
            payment_reference_id=final_order.get("payment_reference_id"),
            reason="Payment executed and reservation consumed.",
        )
