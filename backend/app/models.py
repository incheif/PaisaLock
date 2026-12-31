"""Pydantic v2 workflow & activity payloads serialized via temporalio pydantic_data_converter."""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.policy import OrderItemInput


class PurchaseWorkflowInput(BaseModel):
    workflow_id: str
    items: list[OrderItemInput]
    seller_id: str | None = None
    claimed_total_paise: int | None = None
    natural_language_prompt: str | None = None
    scenario: str | None = None
    price_overrides_paise: dict[str, int] | None = None


class ApprovalSignal(BaseModel):
    approved: bool
    reason: str = ""
    actor: str = "operator"


class WorkflowStatusSnapshot(BaseModel):
    workflow_id: str
    order_id: str | None = None
    status: str
    verdict: str | None = None
    authoritative_total_paise: int = 0
    triggered_rules: list[str] = Field(default_factory=list)
    payment_reference_id: str | None = None
    approval_reason: str | None = None
    detail: str | None = None


class EvaluateAndReserveInput(BaseModel):
    workflow_id: str
    items: list[OrderItemInput]
    seller_id: str | None = None
    claimed_total_paise: int | None = None
    natural_language_prompt: str | None = None
    scenario: str | None = None
    price_overrides_paise: dict[str, int] | None = None


class EvaluateAndReserveOutput(BaseModel):
    order_id: str
    workflow_id: str
    idempotency_key: str
    status: str
    verdict: str
    authoritative_total_paise: int
    triggered_rules: list[str]
    approval_timeout_seconds: int


class PauseOrderInput(BaseModel):
    order_id: str
    timeout_seconds: int


class RecordDecisionInput(BaseModel):
    order_id: str
    approved: bool
    reason: str
    actor: str = "operator"


class ReleaseReservationInput(BaseModel):
    order_id: str
    reason: str
    final_status: str | None = None


class ExecutePaymentInput(BaseModel):
    order_id: str
    workflow_id: str
    idempotency_key: str


class ExecutePaymentOutput(BaseModel):
    status: str  # PAID | ALREADY_PAID | BLOCKED_BY_KILL_SWITCH | PAYMENT_FAILED
    payment_provider: str | None = None
    payment_reference_id: str | None = None
    reason: str | None = None
