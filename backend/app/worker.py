"""Standalone Temporal worker wired with pydantic_data_converter."""

from __future__ import annotations

import asyncio
import logging

from temporalio.client import Client
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.worker import Worker

from app.activities import PaisaLockActivities
from app.config import load_settings
from app.db import LedgerDB
from app.payments import build_payment_provider
from app.workflows import PurchaseWorkflow

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("paisa_lock.worker")


async def run_worker() -> None:
    settings = load_settings()
    db = LedgerDB(settings.database_url)
    db.init_schema()
    provider = build_payment_provider(settings)
    activities = PaisaLockActivities(db=db, payment_provider=provider)

    logger.info(
        "Connecting Temporal worker to %s (namespace=%s, queue=%s, payment_provider=%s)",
        settings.temporal_address,
        settings.temporal_namespace,
        settings.temporal_task_queue,
        provider.name,
    )
    client = await Client.connect(
        settings.temporal_address,
        namespace=settings.temporal_namespace,
        data_converter=pydantic_data_converter,
    )
    worker = Worker(
        client,
        task_queue=settings.temporal_task_queue,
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
    logger.info("PaisaLock worker started. Listening for PurchaseWorkflow tasks...")
    await worker.run()


if __name__ == "__main__":
    asyncio.run(run_worker())
