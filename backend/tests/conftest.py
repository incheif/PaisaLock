"""Shared pytest fixtures for PaisaLock backend tests."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import LedgerDB
from app.main import create_app
from app.payments import MockPaymentProvider


@pytest.fixture()
def temp_db(tmp_path: Path) -> LedgerDB:
    db_file = tmp_path / "test_paisa_lock.db"
    db = LedgerDB(f"sqlite:///{db_file.as_posix()}")
    db.init_schema()
    return db


@pytest.fixture()
def mock_provider() -> MockPaymentProvider:
    return MockPaymentProvider()


@pytest.fixture()
def test_settings(temp_db: LedgerDB) -> Settings:
    return Settings(
        database_url=temp_db.database_url,
        temporal_address="localhost:7233",
        temporal_namespace="default",
        temporal_task_queue="paisa-lock-test-queue",
        temporal_fallback_in_process=True,
        cors_origins=["http://localhost:5173"],
        razorpay_key_id="",
        razorpay_key_secret="",
        razorpay_webhook_secret="whsec_test_secret_123",
    )


@pytest.fixture()
def api_client(
    test_settings: Settings,
    temp_db: LedgerDB,
    mock_provider: MockPaymentProvider,
) -> TestClient:
    app = create_app(
        settings=test_settings,
        db=temp_db,
        payment_provider=mock_provider,
    )
    with TestClient(app) as client:
        yield client
