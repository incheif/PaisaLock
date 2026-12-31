"""Application configuration and safety checks."""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


def validate_razorpay_key(key_id: str | None) -> str:
    """Reject live Razorpay keys immediately; allow only blank (mock) or rzp_test_."""
    normalized = (key_id or "").strip()
    if normalized.startswith("rzp_live_"):
        raise RuntimeError(
            "FATAL SAFETY ERROR: Live Razorpay key ('rzp_live_...') detected in RAZORPAY_KEY_ID. "
            "PaisaLock strictly forbids real-money keys in v1. Use 'rzp_test_...' or leave blank for mock mode."
        )
    if normalized and not normalized.startswith("rzp_test_"):
        raise RuntimeError(
            "Invalid RAZORPAY_KEY_ID prefix. Expected 'rzp_test_...' or empty string for mock mode."
        )
    return normalized


@dataclass(frozen=True)
class Settings:
    database_url: str
    temporal_address: str
    temporal_namespace: str
    temporal_task_queue: str
    temporal_fallback_in_process: bool
    cors_origins: list[str]
    razorpay_key_id: str
    razorpay_key_secret: str
    razorpay_webhook_secret: str


def load_settings() -> Settings:
    key_id = validate_razorpay_key(os.getenv("RAZORPAY_KEY_ID", ""))
    cors_raw = os.getenv("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173")
    origins = [origin.strip() for origin in cors_raw.split(",") if origin.strip()]
    return Settings(
        database_url=os.getenv(
            "DATABASE_URL",
            "postgresql+psycopg://paisa:paisa_dev@localhost:5432/paisa_lock",
        ),
        temporal_address=os.getenv("TEMPORAL_ADDRESS", "localhost:7233"),
        temporal_namespace=os.getenv("TEMPORAL_NAMESPACE", "default"),
        temporal_task_queue=os.getenv("TEMPORAL_TASK_QUEUE", "paisa-lock-queue"),
        temporal_fallback_in_process=os.getenv("TEMPORAL_FALLBACK_IN_PROCESS", "false").lower()
        in {"1", "true", "yes"},
        cors_origins=origins,
        razorpay_key_id=key_id,
        razorpay_key_secret=os.getenv("RAZORPAY_KEY_SECRET", "").strip(),
        razorpay_webhook_secret=os.getenv("RAZORPAY_WEBHOOK_SECRET", "").strip(),
    )
