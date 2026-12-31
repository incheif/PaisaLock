"""Abstract payment adapter with deterministic mock and Razorpay test-mode REST providers.

Hard guardrails:
- Rejects rzp_live_ keys at initialization time.
- Always sends integer paise amounts and currency "INR".
- Derives deterministic receipt from workflow_id + attempt step for idempotent Razorpay creates.
"""

from __future__ import annotations

import hashlib
import hmac
from abc import ABC, abstractmethod
from dataclasses import dataclass

import httpx

from app.config import Settings, validate_razorpay_key
from app.db import derive_idempotency_key


@dataclass(frozen=True)
class PaymentChargeRequest:
    workflow_id: str
    order_id: str
    amount_paise: int
    attempt_step: int = 1
    currency: str = "INR"
    description: str = "PaisaLock supervised grocery reorder"

    @property
    def receipt(self) -> str:
        return derive_idempotency_key(self.workflow_id, self.attempt_step)


@dataclass(frozen=True)
class PaymentChargeResult:
    provider: str
    payment_reference_id: str
    receipt: str
    amount_paise: int
    currency: str
    status: str


class PaymentProvider(ABC):
    name: str

    @abstractmethod
    async def create_order_payment(self, request: PaymentChargeRequest) -> PaymentChargeResult:
        """Create/execute an idempotent payment order in integer paise."""


class MockPaymentProvider(PaymentProvider):
    """Deterministic local sandbox provider (zero external network calls)."""

    name = "mock_sandbox"

    def __init__(self) -> None:
        self.calls: list[PaymentChargeRequest] = []
        self._cache: dict[str, PaymentChargeResult] = {}

    async def create_order_payment(self, request: PaymentChargeRequest) -> PaymentChargeResult:
        if request.amount_paise <= 0:
            raise ValueError("Payment amount must be strictly positive integer paise.")
        receipt = request.receipt
        if receipt in self._cache:
            return self._cache[receipt]
        self.calls.append(request)
        digest = hashlib.sha256(f"{receipt}:{request.amount_paise}".encode("utf-8")).hexdigest()[:12]
        result = PaymentChargeResult(
            provider=self.name,
            payment_reference_id=f"pay_mock_{digest}",
            receipt=receipt,
            amount_paise=int(request.amount_paise),
            currency=request.currency,
            status="captured",
        )
        self._cache[receipt] = result
        return result


class RazorpayTestProvider(PaymentProvider):
    """Razorpay test-mode REST adapter (strictly forbids rzp_live_ keys)."""

    name = "razorpay_test"
    BASE_URL = "https://api.razorpay.com/v1/orders"

    def __init__(self, key_id: str, key_secret: str, timeout_seconds: float = 15.0) -> None:
        validated = validate_razorpay_key(key_id)
        if not validated or not validated.startswith("rzp_test_"):
            raise RuntimeError("RazorpayTestProvider requires a valid 'rzp_test_' RAZORPAY_KEY_ID.")
        if not key_secret:
            raise RuntimeError("RAZORPAY_KEY_SECRET must be set for RazorpayTestProvider.")
        self._key_id = validated
        self._key_secret = key_secret
        self._timeout = timeout_seconds

    async def create_order_payment(self, request: PaymentChargeRequest) -> PaymentChargeResult:
        if request.amount_paise <= 0:
            raise ValueError("Payment amount must be strictly positive integer paise.")
        payload = {
            "amount": int(request.amount_paise),
            "currency": "INR",
            "receipt": request.receipt,
            "notes": {
                "workflow_id": request.workflow_id,
                "order_id": request.order_id,
                "mode": "paisa_lock_test_sandbox",
            },
        }
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            response = await client.post(
                self.BASE_URL,
                auth=(self._key_id, self._key_secret),
                json=payload,
            )
            response.raise_for_status()
            data = response.json()

        return PaymentChargeResult(
            provider=self.name,
            payment_reference_id=str(data["id"]),
            receipt=str(data.get("receipt", request.receipt)),
            amount_paise=int(data.get("amount", request.amount_paise)),
            currency=str(data.get("currency", "INR")),
            status=str(data.get("status", "created")),
        )


def build_payment_provider(settings: Settings) -> PaymentProvider:
    """Return RazorpayTestProvider when test keys are configured, else MockPaymentProvider."""
    validate_razorpay_key(settings.razorpay_key_id)
    if settings.razorpay_key_id and settings.razorpay_key_secret:
        return RazorpayTestProvider(
            key_id=settings.razorpay_key_id,
            key_secret=settings.razorpay_key_secret,
        )
    return MockPaymentProvider()


def verify_razorpay_webhook_signature(
    raw_body: bytes,
    signature_header: str | None,
    webhook_secret: str,
) -> bool:
    """Verify X-Razorpay-Signature using constant-time HMAC-SHA256 over raw body."""
    if not webhook_secret:
        return True
    if not signature_header:
        return False
    expected = hmac.new(
        webhook_secret.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature_header.strip())
