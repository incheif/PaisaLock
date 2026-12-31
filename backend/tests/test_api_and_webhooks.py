"""Integration tests for FastAPI endpoints, presets, kill switch, and Razorpay webhooks."""

from __future__ import annotations

import hashlib
import hmac
import json

from fastapi.testclient import TestClient

from app.db import LedgerDB
from app.payments import MockPaymentProvider


def test_catalog_and_health(api_client: TestClient) -> None:
    health = api_client.get("/health")
    assert health.status_code == 200
    assert health.json()["mode"] == "TEST_SANDBOX"

    cat = api_client.get("/api/catalog")
    assert cat.status_code == 200
    items = cat.json()["items"]
    assert len(items) == 8
    assert all(isinstance(i["price_paise"], int) for i in items)


def test_routine_reorder_auto_paid(api_client: TestClient, temp_db: LedgerDB) -> None:
    resp = api_client.post("/api/scenarios/routine_reorder")
    assert resp.status_code == 200
    order = resp.json()["order"]
    assert order["verdict"] == "ALLOW"
    assert order["status"] == "PAID"
    assert order["payment_reference_id"].startswith("pay_mock_")

    events = [e["event_type"] for e in temp_db.list_audit_events(order_id=order["id"])]
    assert {"received", "evaluated", "reserved", "payment_attempted", "paid"}.issubset(set(events))


def test_price_spike_paused_and_kill_switch_blocks_on_resume(
    api_client: TestClient,
    temp_db: LedgerDB,
    mock_provider: MockPaymentProvider,
) -> None:
    # 1. Create +40% price spike order -> PAUSED_FOR_APPROVAL
    resp = api_client.post("/api/scenarios/price_spike")
    assert resp.status_code == 200
    order = resp.json()["order"]
    assert order["verdict"] == "REQUIRE_APPROVAL"
    assert order["status"] == "PAUSED_FOR_APPROVAL"
    assert temp_db.get_daily_spend_summary()["reserved_24h_paise"] == order["total_paise"]

    # 2. Engage global kill switch while order sits in approval queue
    ks = api_client.post(
        "/api/kill-switch",
        json={"enabled": True, "reason": "Emergency price anomaly halt"},
    )
    assert ks.status_code == 200
    assert ks.json()["policy"]["kill_switch_enabled"] is True

    # 3. Attempt to approve -> MUST be blocked by kill switch re-check, 0 charges, reservation released
    app_resp = api_client.post(
        f"/api/approvals/{order['id']}/approve",
        json={"reason": "Trying to approve after halt"},
    )
    assert app_resp.status_code == 200
    final_order = app_resp.json()["order"]
    assert final_order["status"] == "BLOCKED_BY_KILL_SWITCH"
    assert final_order["payment_reference_id"] is None
    assert len(mock_provider.calls) == 0
    assert temp_db.get_daily_spend_summary()["reserved_24h_paise"] == 0

    events = [e["event_type"] for e in temp_db.list_audit_events(order_id=order["id"])]
    assert "blocked_by_kill_switch" in events
    assert "reservation_released" in events


def test_unlisted_seller_and_tampered_total_scenarios(api_client: TestClient) -> None:
    unlisted = api_client.post("/api/scenarios/unlisted_seller").json()["order"]
    assert unlisted["verdict"] == "BLOCK"
    assert unlisted["status"] == "BLOCKED"
    assert "SELLER_ALLOWLIST" in unlisted["triggered_rules"]

    tampered = api_client.post("/api/scenarios/tampered_total").json()["order"]
    assert tampered["verdict"] == "BLOCK"
    assert tampered["status"] == "BLOCKED"
    assert "ORDER_INTEGRITY" in tampered["triggered_rules"]
    assert tampered["total_paise"] == 28_500  # authoritative atta price preserved


def test_daily_cap_race_scenario_via_api(api_client: TestClient, temp_db: LedgerDB) -> None:
    resp = api_client.post("/api/scenarios/daily_cap_race")
    assert resp.status_code == 200
    orders = resp.json()["orders"]
    assert len(orders) == 2
    verdicts = sorted([o["verdict"] for o in orders])
    assert verdicts == ["BLOCK", "REQUIRE_APPROVAL"]
    assert temp_db.get_daily_spend_summary()["used_plus_reserved_paise"] == 90_000


def test_razorpay_webhook_signature_and_replay_dedup(
    api_client: TestClient,
    temp_db: LedgerDB,
) -> None:
    # Create a paused order to settle via webhook
    order = api_client.post("/api/scenarios/price_spike").json()["order"]
    payload = {
        "event": "payment.captured",
        "payload": {
            "payment": {
                "entity": {
                    "id": "pay_rzp_test_001",
                    "order_id": "order_rzp_test_001",
                    "amount": order["total_paise"],
                    "currency": "INR",
                    "notes": {
                        "order_id": order["id"],
                        "workflow_id": order["workflow_id"],
                    },
                }
            }
        },
    }
    raw = json.dumps(payload).encode("utf-8")
    secret = "whsec_test_secret_123"
    valid_sig = hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()

    # Invalid signature must be rejected with 401
    bad_resp = api_client.post(
        "/webhooks/razorpay",
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-Razorpay-Signature": "deadbeef_invalid",
            "x-razorpay-event-id": "evt_test_001",
        },
    )
    assert bad_resp.status_code == 401

    # Valid signature transitions order to PAID
    ok_resp = api_client.post(
        "/webhooks/razorpay",
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-Razorpay-Signature": valid_sig,
            "x-razorpay-event-id": "evt_test_001",
        },
    )
    assert ok_resp.status_code == 200
    body = ok_resp.json()
    assert body["status"] == "processed"
    assert body["transitioned_to_paid"] is True

    # Replay with exact same x-razorpay-event-id must be deduplicated
    replay_resp = api_client.post(
        "/webhooks/razorpay",
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-Razorpay-Signature": valid_sig,
            "x-razorpay-event-id": "evt_test_001",
        },
    )
    assert replay_resp.status_code == 200
    assert replay_resp.json()["status"] == "duplicate"

    updated = temp_db.get_order(order["id"])
    assert updated is not None and updated["status"] == "PAID"
    assert updated["payment_reference_id"] == "pay_rzp_test_001"
    wh_events = temp_db.list_audit_events(order_id=order["id"], event_type="webhook_processed")
    assert len(wh_events) == 1
