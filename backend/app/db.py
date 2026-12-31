"""Concurrency-safe SQLAlchemy ledger, reservations, append-only audit log, and webhook dedup.

Tables:
- policy_config (singleton row id=1, also used as SELECT ... FOR UPDATE lock row)
- orders
- spend_reservations
- audit_events (append-only)
- webhook_events (unique event_id for deduplication)
"""

from __future__ import annotations

import hashlib
import json
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    create_engine,
    event,
    func,
    select,
)
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from app.policy import (
    DEFAULT_ALLOWED_SELLERS,
    DEFAULT_APPROVAL_TIMEOUT_SECONDS,
    DEFAULT_DAILY_CAP_PAISE,
    DEFAULT_PER_ORDER_CAP_PAISE,
    DEFAULT_PRICE_DRIFT_PCT_THRESHOLD,
    OrderEvaluationInput,
    PolicyConfigSnapshot,
    PolicyEvaluationResult,
    PolicyVerdict,
    build_catalog_with_price_overrides,
    evaluate_policy,
)

# Canonical audit event types (SPEC.md)
AUDIT_RECEIVED = "received"
AUDIT_EVALUATED = "evaluated"
AUDIT_RESERVED = "reserved"
AUDIT_PAUSED_FOR_APPROVAL = "paused_for_approval"
AUDIT_APPROVED = "approved"
AUDIT_REJECTED = "rejected"
AUDIT_TIMED_OUT = "timed_out"
AUDIT_BLOCKED_BY_KILL_SWITCH = "blocked_by_kill_switch"
AUDIT_PAYMENT_ATTEMPTED = "payment_attempted"
AUDIT_PAID = "paid"
AUDIT_RESERVATION_RELEASED = "reservation_released"
AUDIT_WEBHOOK_PROCESSED = "webhook_processed"

# Operational audit event types
AUDIT_BLOCKED = "blocked"
AUDIT_PAYMENT_FAILED = "payment_failed"
AUDIT_POLICY_UPDATED = "policy_updated"
AUDIT_POLICY_RESET = "policy_reset"
AUDIT_KILL_SWITCH_TOGGLED = "kill_switch_toggled"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def derive_idempotency_key(workflow_id: str, attempt_step: int = 1) -> str:
    """Deterministic receipt/idempotency key (<= 40 chars for Razorpay receipt field)."""
    raw = f"{workflow_id}-step-{attempt_step}"
    if len(raw) <= 40:
        return raw
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    return f"pl-{digest}-s{attempt_step}"


class Base(DeclarativeBase):
    pass


class PolicyConfigRow(Base):
    __tablename__ = "policy_config"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    per_order_cap_paise: Mapped[int] = mapped_column(BigInteger, nullable=False, default=DEFAULT_PER_ORDER_CAP_PAISE)
    daily_cap_paise: Mapped[int] = mapped_column(BigInteger, nullable=False, default=DEFAULT_DAILY_CAP_PAISE)
    price_drift_pct_threshold: Mapped[int] = mapped_column(Integer, nullable=False, default=DEFAULT_PRICE_DRIFT_PCT_THRESHOLD)
    allowed_sellers_json: Mapped[str] = mapped_column(
        Text, nullable=False, default=lambda: json.dumps(DEFAULT_ALLOWED_SELLERS)
    )
    approval_timeout_seconds: Mapped[int] = mapped_column(
        Integer, nullable=False, default=DEFAULT_APPROVAL_TIMEOUT_SECONDS
    )
    kill_switch_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    kill_switch_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    kill_switch_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    kill_switch_history_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    def to_snapshot(self) -> PolicyConfigSnapshot:
        return PolicyConfigSnapshot(
            per_order_cap_paise=int(self.per_order_cap_paise),
            daily_cap_paise=int(self.daily_cap_paise),
            price_drift_pct_threshold=int(self.price_drift_pct_threshold),
            allowed_sellers=list(json.loads(self.allowed_sellers_json)),
            approval_timeout_seconds=int(self.approval_timeout_seconds),
            kill_switch_enabled=bool(self.kill_switch_enabled),
            kill_switch_reason=self.kill_switch_reason,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "per_order_cap_paise": int(self.per_order_cap_paise),
            "daily_cap_paise": int(self.daily_cap_paise),
            "price_drift_pct_threshold": int(self.price_drift_pct_threshold),
            "allowed_sellers": list(json.loads(self.allowed_sellers_json)),
            "approval_timeout_seconds": int(self.approval_timeout_seconds),
            "kill_switch_enabled": bool(self.kill_switch_enabled),
            "kill_switch_reason": self.kill_switch_reason,
            "kill_switch_updated_at": self.kill_switch_updated_at.isoformat() if self.kill_switch_updated_at else None,
            "kill_switch_history": json.loads(self.kill_switch_history_json),
            "updated_at": self.updated_at.isoformat(),
        }


class OrderRow(Base):
    __tablename__ = "orders"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: str(uuid.uuid4()))
    workflow_id: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    status: Mapped[str] = mapped_column(String(48), nullable=False, index=True, default="RECEIVED")
    verdict: Mapped[str | None] = mapped_column(String(32), nullable=True)
    seller_id: Mapped[str] = mapped_column(String(128), nullable=False, default="seller_unknown")
    items_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    total_paise: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    claimed_total_paise: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    baseline_total_paise: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    triggered_rules_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    rule_results_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    eval_latency_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    natural_language_prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    scenario: Mapped[str | None] = mapped_column(String(64), nullable=True)
    approval_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    approval_decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approval_deadline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    payment_provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    payment_reference_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    payment_attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "workflow_id": self.workflow_id,
            "idempotency_key": self.idempotency_key,
            "status": self.status,
            "verdict": self.verdict,
            "seller_id": self.seller_id,
            "items": json.loads(self.items_json),
            "total_paise": int(self.total_paise),
            "claimed_total_paise": int(self.claimed_total_paise) if self.claimed_total_paise is not None else None,
            "baseline_total_paise": int(self.baseline_total_paise),
            "triggered_rules": json.loads(self.triggered_rules_json),
            "rule_results": json.loads(self.rule_results_json),
            "eval_latency_ms": float(self.eval_latency_ms),
            "natural_language_prompt": self.natural_language_prompt,
            "scenario": self.scenario,
            "approval_reason": self.approval_reason,
            "approval_decided_at": self.approval_decided_at.isoformat() if self.approval_decided_at else None,
            "approval_deadline_at": self.approval_deadline_at.isoformat() if self.approval_deadline_at else None,
            "payment_provider": self.payment_provider,
            "payment_reference_id": self.payment_reference_id,
            "payment_attempt_count": int(self.payment_attempt_count),
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }


class SpendReservationRow(Base):
    __tablename__ = "spend_reservations"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: str(uuid.uuid4()))
    order_id: Mapped[str] = mapped_column(String(64), ForeignKey("orders.id"), unique=True, nullable=False, index=True)
    workflow_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    amount_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, index=True, default="RESERVED")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class AuditEventRow(Base):
    """Append-only audit trail. Rows are never updated or deleted."""

    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    workflow_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    actor: Mapped[str] = mapped_column(String(64), nullable=False, default="system")
    payload_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, index=True)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "order_id": self.order_id,
            "workflow_id": self.workflow_id,
            "event_type": self.event_type,
            "actor": self.actor,
            "payload": json.loads(self.payload_json),
            "created_at": self.created_at.isoformat(),
        }


class WebhookEventRow(Base):
    """Inbound webhook deduplication ledger (unique event_id)."""

    __tablename__ = "webhook_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    order_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    signature_valid: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    processed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


# In-process lock used ONLY for SQLite fallback so concurrent thread tests serialize cleanly
# just like PostgreSQL row-level SELECT ... FOR UPDATE.
_SQLITE_WRITE_LOCK = threading.RLock()


class LedgerDB:
    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        self.is_sqlite = database_url.startswith("sqlite")
        connect_args: dict[str, Any] = {}
        if self.is_sqlite:
            connect_args = {"check_same_thread": False, "timeout": 30}
        self.engine: Engine = create_engine(
            database_url,
            future=True,
            pool_pre_ping=True,
            connect_args=connect_args,
        )
        if self.is_sqlite:
            @event.listens_for(self.engine, "connect")
            def _set_sqlite_pragma(dbapi_connection: Any, _connection_record: Any) -> None:
                cursor = dbapi_connection.cursor()
                cursor.execute("PRAGMA journal_mode=WAL;")
                cursor.execute("PRAGMA foreign_keys=ON;")
                cursor.close()

        self.SessionLocal = sessionmaker(bind=self.engine, autoflush=False, expire_on_commit=False)

    def init_schema(self) -> None:
        Base.metadata.create_all(self.engine)
        with self.session_scope() as session:
            row = session.get(PolicyConfigRow, 1)
            if row is None:
                row = PolicyConfigRow(
                    id=1,
                    per_order_cap_paise=DEFAULT_PER_ORDER_CAP_PAISE,
                    daily_cap_paise=DEFAULT_DAILY_CAP_PAISE,
                    price_drift_pct_threshold=DEFAULT_PRICE_DRIFT_PCT_THRESHOLD,
                    allowed_sellers_json=json.dumps(DEFAULT_ALLOWED_SELLERS),
                    approval_timeout_seconds=DEFAULT_APPROVAL_TIMEOUT_SECONDS,
                    kill_switch_enabled=False,
                    kill_switch_reason=None,
                    kill_switch_updated_at=None,
                    kill_switch_history_json="[]",
                    updated_at=utcnow(),
                )
                session.add(row)

    @contextmanager
    def session_scope(self) -> Iterator[Session]:
        session = self.SessionLocal()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def _lock_policy_row(self, session: Session) -> PolicyConfigRow:
        """Acquire exclusive lock on singleton policy_config row (id=1).

        On PostgreSQL this executes SELECT ... FOR UPDATE, serializing concurrent
        rolling-24h cap checks across processes and workers.
        """
        stmt = select(PolicyConfigRow).where(PolicyConfigRow.id == 1)
        if not self.is_sqlite:
            stmt = stmt.with_for_update()
        row = session.execute(stmt).scalar_one_or_none()
        if row is None:
            row = PolicyConfigRow(id=1, updated_at=utcnow())
            session.add(row)
            session.flush()
        return row

    def append_audit(
        self,
        session: Session,
        event_type: str,
        *,
        order_id: str | None = None,
        workflow_id: str | None = None,
        actor: str = "system",
        payload: dict[str, Any] | None = None,
    ) -> AuditEventRow:
        ev = AuditEventRow(
            order_id=order_id,
            workflow_id=workflow_id,
            event_type=event_type,
            actor=actor,
            payload_json=json.dumps(payload or {}, default=str),
            created_at=utcnow(),
        )
        session.add(ev)
        session.flush()
        return ev

    def _compute_rolling_24h_totals(self, session: Session) -> tuple[int, int]:
        cutoff = utcnow() - timedelta(hours=24)
        spent_stmt = select(func.coalesce(func.sum(SpendReservationRow.amount_paise), 0)).where(
            SpendReservationRow.status == "CONSUMED",
            SpendReservationRow.created_at >= cutoff,
        )
        reserved_stmt = select(func.coalesce(func.sum(SpendReservationRow.amount_paise), 0)).where(
            SpendReservationRow.status == "RESERVED",
            SpendReservationRow.created_at >= cutoff,
        )
        spent = int(session.execute(spent_stmt).scalar_one() or 0)
        reserved = int(session.execute(reserved_stmt).scalar_one() or 0)
        return spent, reserved

    def get_daily_spend_summary(self) -> dict[str, int]:
        with self.session_scope() as session:
            policy = session.get(PolicyConfigRow, 1)
            spent, reserved = self._compute_rolling_24h_totals(session)
            cap = int(policy.daily_cap_paise) if policy else DEFAULT_DAILY_CAP_PAISE
            return {
                "spent_24h_paise": spent,
                "reserved_24h_paise": reserved,
                "used_plus_reserved_paise": spent + reserved,
                "daily_cap_paise": cap,
                "remaining_paise": max(0, cap - (spent + reserved)),
            }

    def get_policy(self) -> dict[str, Any]:
        with self.session_scope() as session:
            row = session.get(PolicyConfigRow, 1)
            if row is None:
                self.init_schema()
                row = session.get(PolicyConfigRow, 1)
            return row.to_dict()

    def update_policy(
        self,
        *,
        per_order_cap_paise: int | None = None,
        daily_cap_paise: int | None = None,
        price_drift_pct_threshold: int | None = None,
        allowed_sellers: list[str] | None = None,
        approval_timeout_seconds: int | None = None,
        actor: str = "operator",
    ) -> dict[str, Any]:
        with _SQLITE_WRITE_LOCK if self.is_sqlite else _null_ctx():
            with self.session_scope() as session:
                row = self._lock_policy_row(session)
                before = row.to_dict()
                if per_order_cap_paise is not None:
                    row.per_order_cap_paise = int(per_order_cap_paise)
                if daily_cap_paise is not None:
                    row.daily_cap_paise = int(daily_cap_paise)
                if price_drift_pct_threshold is not None:
                    row.price_drift_pct_threshold = int(price_drift_pct_threshold)
                if allowed_sellers is not None:
                    cleaned = sorted({s.strip() for s in allowed_sellers if s.strip()})
                    row.allowed_sellers_json = json.dumps(cleaned)
                if approval_timeout_seconds is not None:
                    row.approval_timeout_seconds = int(approval_timeout_seconds)
                row.updated_at = utcnow()
                after = row.to_dict()
                self.append_audit(
                    session,
                    AUDIT_POLICY_UPDATED,
                    actor=actor,
                    payload={"before": before, "after": after},
                )
                return after

    def reset_policy(self, actor: str = "operator") -> dict[str, Any]:
        with _SQLITE_WRITE_LOCK if self.is_sqlite else _null_ctx():
            with self.session_scope() as session:
                row = self._lock_policy_row(session)
                row.per_order_cap_paise = DEFAULT_PER_ORDER_CAP_PAISE
                row.daily_cap_paise = DEFAULT_DAILY_CAP_PAISE
                row.price_drift_pct_threshold = DEFAULT_PRICE_DRIFT_PCT_THRESHOLD
                row.allowed_sellers_json = json.dumps(DEFAULT_ALLOWED_SELLERS)
                row.approval_timeout_seconds = DEFAULT_APPROVAL_TIMEOUT_SECONDS
                row.kill_switch_enabled = False
                row.kill_switch_reason = None
                row.kill_switch_updated_at = utcnow()
                row.updated_at = utcnow()
                data = row.to_dict()
                self.append_audit(
                    session,
                    AUDIT_POLICY_RESET,
                    actor=actor,
                    payload={"reset_to": data},
                )
                return data

    def set_kill_switch(self, enabled: bool, reason: str, actor: str = "operator") -> dict[str, Any]:
        with _SQLITE_WRITE_LOCK if self.is_sqlite else _null_ctx():
            with self.session_scope() as session:
                row = self._lock_policy_row(session)
                now = utcnow()
                row.kill_switch_enabled = bool(enabled)
                row.kill_switch_reason = reason.strip() or ("Manual halt" if enabled else "Manual resume")
                row.kill_switch_updated_at = now
                row.updated_at = now
                history = json.loads(row.kill_switch_history_json)
                history.insert(
                    0,
                    {
                        "enabled": bool(enabled),
                        "reason": row.kill_switch_reason,
                        "actor": actor,
                        "timestamp": now.isoformat(),
                    },
                )
                row.kill_switch_history_json = json.dumps(history[:50])
                self.append_audit(
                    session,
                    AUDIT_KILL_SWITCH_TOGGLED,
                    actor=actor,
                    payload={
                        "enabled": bool(enabled),
                        "reason": row.kill_switch_reason,
                    },
                )
                return row.to_dict()

    def is_kill_switch_enabled(self) -> tuple[bool, str | None]:
        with self.session_scope() as session:
            row = session.get(PolicyConfigRow, 1)
            if row is None:
                return False, None
            return bool(row.kill_switch_enabled), row.kill_switch_reason

    def evaluate_and_reserve_atomic(
        self,
        *,
        workflow_id: str,
        order_input: OrderEvaluationInput,
        scenario: str | None = None,
        price_overrides_paise: dict[str, int] | None = None,
    ) -> tuple[dict[str, Any], PolicyEvaluationResult, int]:
        """Atomically evaluate policy and reserve funds under SELECT ... FOR UPDATE lock.

        Returns (order_dict, evaluation_result, approval_timeout_seconds).
        """
        catalog = build_catalog_with_price_overrides(price_overrides_paise)
        with _SQLITE_WRITE_LOCK if self.is_sqlite else _null_ctx():
            with self.session_scope() as session:
                # Row-level exclusive lock serializes concurrent rolling 24h cap checks.
                policy_row = self._lock_policy_row(session)
                policy = policy_row.to_snapshot()

                # Idempotent check if workflow_id already recorded.
                existing = session.execute(
                    select(OrderRow).where(OrderRow.workflow_id == workflow_id)
                ).scalar_one_or_none()
                if existing is not None:
                    spent, reserved = self._compute_rolling_24h_totals(session)
                    cached_eval = PolicyEvaluationResult(
                        verdict=PolicyVerdict(existing.verdict or "BLOCK"),
                        effective_seller_id=existing.seller_id,
                        authoritative_total_paise=int(existing.total_paise),
                        baseline_total_paise=int(existing.baseline_total_paise),
                        claimed_total_paise=int(existing.claimed_total_paise)
                        if existing.claimed_total_paise is not None
                        else None,
                        spent_24h_paise=spent,
                        reserved_24h_paise=reserved,
                        projected_24h_paise=spent + reserved,
                        triggered_rule_codes=json.loads(existing.triggered_rules_json),
                        rules=json.loads(existing.rule_results_json),
                        line_items=json.loads(existing.items_json),
                        eval_latency_ms=float(existing.eval_latency_ms),
                    )
                    return existing.to_dict(), cached_eval, policy.approval_timeout_seconds

                spent_24h, reserved_24h = self._compute_rolling_24h_totals(session)
                evaluation = evaluate_policy(
                    order=order_input,
                    policy=policy,
                    spent_24h_paise=spent_24h,
                    reserved_24h_paise=reserved_24h,
                    catalog=catalog,
                )

                now = utcnow()
                idempotency_key = derive_idempotency_key(workflow_id, attempt_step=1)
                if evaluation.verdict == PolicyVerdict.BLOCK:
                    if "KILL_SWITCH" in evaluation.triggered_rule_codes:
                        initial_status = "BLOCKED_BY_KILL_SWITCH"
                    else:
                        initial_status = "BLOCKED"
                else:
                    initial_status = "RESERVED"

                order_row = OrderRow(
                    id=str(uuid.uuid4()),
                    workflow_id=workflow_id,
                    idempotency_key=idempotency_key,
                    status=initial_status,
                    verdict=evaluation.verdict.value,
                    seller_id=evaluation.effective_seller_id,
                    items_json=json.dumps([li.model_dump() for li in evaluation.line_items]),
                    total_paise=evaluation.authoritative_total_paise,
                    claimed_total_paise=evaluation.claimed_total_paise,
                    baseline_total_paise=evaluation.baseline_total_paise,
                    triggered_rules_json=json.dumps(evaluation.triggered_rule_codes),
                    rule_results_json=json.dumps([r.model_dump() for r in evaluation.rules]),
                    eval_latency_ms=evaluation.eval_latency_ms,
                    natural_language_prompt=order_input.natural_language_prompt,
                    scenario=scenario,
                    created_at=now,
                    updated_at=now,
                )
                session.add(order_row)
                session.flush()

                self.append_audit(
                    session,
                    AUDIT_RECEIVED,
                    order_id=order_row.id,
                    workflow_id=workflow_id,
                    actor="agent",
                    payload={
                        "items": [i.model_dump() for i in order_input.items],
                        "seller_id": order_input.seller_id,
                        "claimed_total_paise": order_input.claimed_total_paise,
                        "scenario": scenario,
                        "natural_language_prompt": order_input.natural_language_prompt,
                    },
                )
                self.append_audit(
                    session,
                    AUDIT_EVALUATED,
                    order_id=order_row.id,
                    workflow_id=workflow_id,
                    actor="policy_engine",
                    payload={
                        "verdict": evaluation.verdict.value,
                        "authoritative_total_paise": evaluation.authoritative_total_paise,
                        "triggered_rules": evaluation.triggered_rule_codes,
                        "eval_latency_ms": evaluation.eval_latency_ms,
                        "spent_24h_paise": spent_24h,
                        "reserved_24h_paise": reserved_24h,
                        "daily_cap_paise": policy.daily_cap_paise,
                    },
                )

                if evaluation.verdict in (PolicyVerdict.ALLOW, PolicyVerdict.REQUIRE_APPROVAL):
                    reservation = SpendReservationRow(
                        id=str(uuid.uuid4()),
                        order_id=order_row.id,
                        workflow_id=workflow_id,
                        amount_paise=evaluation.authoritative_total_paise,
                        status="RESERVED",
                        created_at=now,
                        updated_at=now,
                    )
                    session.add(reservation)
                    session.flush()
                    self.append_audit(
                        session,
                        AUDIT_RESERVED,
                        order_id=order_row.id,
                        workflow_id=workflow_id,
                        actor="ledger",
                        payload={
                            "reservation_id": reservation.id,
                            "amount_paise": evaluation.authoritative_total_paise,
                            "projected_24h_paise": evaluation.projected_24h_paise,
                            "daily_cap_paise": policy.daily_cap_paise,
                        },
                    )
                else:
                    terminal_event = (
                        AUDIT_BLOCKED_BY_KILL_SWITCH
                        if initial_status == "BLOCKED_BY_KILL_SWITCH"
                        else AUDIT_BLOCKED
                    )
                    self.append_audit(
                        session,
                        terminal_event,
                        order_id=order_row.id,
                        workflow_id=workflow_id,
                        actor="policy_engine",
                        payload={
                            "triggered_rules": evaluation.triggered_rule_codes,
                            "authoritative_total_paise": evaluation.authoritative_total_paise,
                        },
                    )

                return order_row.to_dict(), evaluation, policy.approval_timeout_seconds

    def mark_paused_for_approval(self, order_id: str, timeout_seconds: int) -> dict[str, Any]:
        with _SQLITE_WRITE_LOCK if self.is_sqlite else _null_ctx():
            with self.session_scope() as session:
                order = self._lock_order_row(session, order_id)
                now = utcnow()
                deadline = now + timedelta(seconds=timeout_seconds)
                order.status = "PAUSED_FOR_APPROVAL"
                order.approval_deadline_at = deadline
                order.updated_at = now
                self.append_audit(
                    session,
                    AUDIT_PAUSED_FOR_APPROVAL,
                    order_id=order.id,
                    workflow_id=order.workflow_id,
                    actor="workflow",
                    payload={
                        "timeout_seconds": timeout_seconds,
                        "approval_deadline_at": deadline.isoformat(),
                        "triggered_rules": json.loads(order.triggered_rules_json),
                    },
                )
                return order.to_dict()

    def record_approval_decision(
        self, order_id: str, approved: bool, reason: str, actor: str = "operator"
    ) -> dict[str, Any]:
        with _SQLITE_WRITE_LOCK if self.is_sqlite else _null_ctx():
            with self.session_scope() as session:
                order = self._lock_order_row(session, order_id)
                now = utcnow()
                order.approval_reason = reason.strip() or ("Approved by operator" if approved else "Rejected by operator")
                order.approval_decided_at = now
                order.updated_at = now
                order.status = "APPROVED" if approved else "REJECTED"
                self.append_audit(
                    session,
                    AUDIT_APPROVED if approved else AUDIT_REJECTED,
                    order_id=order.id,
                    workflow_id=order.workflow_id,
                    actor=actor,
                    payload={"reason": order.approval_reason},
                )
                return order.to_dict()

    def record_timeout(self, order_id: str, timeout_seconds: int) -> dict[str, Any]:
        with _SQLITE_WRITE_LOCK if self.is_sqlite else _null_ctx():
            with self.session_scope() as session:
                order = self._lock_order_row(session, order_id)
                now = utcnow()
                order.status = "TIMED_OUT"
                order.approval_reason = f"Approval window expired after {timeout_seconds}s"
                order.approval_decided_at = now
                order.updated_at = now
                self.append_audit(
                    session,
                    AUDIT_TIMED_OUT,
                    order_id=order.id,
                    workflow_id=order.workflow_id,
                    actor="workflow",
                    payload={"timeout_seconds": timeout_seconds},
                )
                return order.to_dict()

    def release_reservation(self, order_id: str, reason: str, final_status: str | None = None) -> dict[str, Any]:
        with _SQLITE_WRITE_LOCK if self.is_sqlite else _null_ctx():
            with self.session_scope() as session:
                order = self._lock_order_row(session, order_id)
                now = utcnow()
                if final_status is not None:
                    order.status = final_status
                order.updated_at = now

                if final_status == "BLOCKED_BY_KILL_SWITCH":
                    self.append_audit(
                        session,
                        AUDIT_BLOCKED_BY_KILL_SWITCH,
                        order_id=order.id,
                        workflow_id=order.workflow_id,
                        actor="kill_switch_guard",
                        payload={"reason": reason},
                    )

                res = session.execute(
                    select(SpendReservationRow).where(SpendReservationRow.order_id == order_id)
                ).scalar_one_or_none()
                if res is not None and res.status == "RESERVED":
                    res.status = "RELEASED"
                    res.updated_at = now
                    self.append_audit(
                        session,
                        AUDIT_RESERVATION_RELEASED,
                        order_id=order.id,
                        workflow_id=order.workflow_id,
                        actor="ledger",
                        payload={
                            "reservation_id": res.id,
                            "amount_paise": int(res.amount_paise),
                            "reason": reason,
                        },
                    )
                return order.to_dict()

    def prepare_payment_attempt(
        self, order_id: str, idempotency_key: str
    ) -> dict[str, Any]:
        """Re-check kill switch and idempotency under row lock BEFORE charging payment provider.

        Returns dict with action: 'ALREADY_PAID' | 'BLOCKED_BY_KILL_SWITCH' | 'PROCEED'.
        """
        with _SQLITE_WRITE_LOCK if self.is_sqlite else _null_ctx():
            with self.session_scope() as session:
                policy = self._lock_policy_row(session)
                order = self._lock_order_row(session, order_id)

                if order.status == "PAID" and order.payment_reference_id:
                    return {
                        "action": "ALREADY_PAID",
                        "order": order.to_dict(),
                        "payment_reference_id": order.payment_reference_id,
                        "payment_provider": order.payment_provider,
                    }

                if policy.kill_switch_enabled:
                    reason = policy.kill_switch_reason or "Kill switch activated prior to charge"
                    order.status = "BLOCKED_BY_KILL_SWITCH"
                    order.updated_at = utcnow()
                    self.append_audit(
                        session,
                        AUDIT_BLOCKED_BY_KILL_SWITCH,
                        order_id=order.id,
                        workflow_id=order.workflow_id,
                        actor="kill_switch_guard",
                        payload={"reason": reason, "stage": "pre_charge_recheck"},
                    )
                    res = session.execute(
                        select(SpendReservationRow).where(SpendReservationRow.order_id == order_id)
                    ).scalar_one_or_none()
                    if res is not None and res.status == "RESERVED":
                        res.status = "RELEASED"
                        res.updated_at = utcnow()
                        self.append_audit(
                            session,
                            AUDIT_RESERVATION_RELEASED,
                            order_id=order.id,
                            workflow_id=order.workflow_id,
                            actor="ledger",
                            payload={
                                "reservation_id": res.id,
                                "amount_paise": int(res.amount_paise),
                                "reason": f"Kill switch re-check: {reason}",
                            },
                        )
                    return {
                        "action": "BLOCKED_BY_KILL_SWITCH",
                        "reason": reason,
                        "order": order.to_dict(),
                    }

                order.payment_attempt_count = int(order.payment_attempt_count) + 1
                order.status = "PAYMENT_ATTEMPTED"
                order.updated_at = utcnow()
                self.append_audit(
                    session,
                    AUDIT_PAYMENT_ATTEMPTED,
                    order_id=order.id,
                    workflow_id=order.workflow_id,
                    actor="payment_adapter",
                    payload={
                        "idempotency_key": idempotency_key,
                        "amount_paise": int(order.total_paise),
                        "attempt": int(order.payment_attempt_count),
                    },
                )
                return {
                    "action": "PROCEED",
                    "order": order.to_dict(),
                    "amount_paise": int(order.total_paise),
                    "idempotency_key": idempotency_key,
                    "workflow_id": order.workflow_id,
                }

    def finalize_payment_paid(
        self,
        order_id: str,
        *,
        provider: str,
        payment_reference_id: str,
        actor: str = "payment_adapter",
        extra_payload: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Mark order PAID and reservation CONSUMED at most once.

        Returns (order_dict, newly_transitioned).
        """
        with _SQLITE_WRITE_LOCK if self.is_sqlite else _null_ctx():
            with self.session_scope() as session:
                order = self._lock_order_row(session, order_id)
                if order.status == "PAID":
                    return order.to_dict(), False

                now = utcnow()
                order.status = "PAID"
                order.payment_provider = provider
                order.payment_reference_id = payment_reference_id
                order.updated_at = now

                res = session.execute(
                    select(SpendReservationRow).where(SpendReservationRow.order_id == order_id)
                ).scalar_one_or_none()
                if res is not None:
                    res.status = "CONSUMED"
                    res.updated_at = now

                payload = {
                    "provider": provider,
                    "payment_reference_id": payment_reference_id,
                    "amount_paise": int(order.total_paise),
                    "idempotency_key": order.idempotency_key,
                }
                if extra_payload:
                    payload.update(extra_payload)
                self.append_audit(
                    session,
                    AUDIT_PAID,
                    order_id=order.id,
                    workflow_id=order.workflow_id,
                    actor=actor,
                    payload=payload,
                )
                return order.to_dict(), True

    def record_payment_failure(self, order_id: str, error: str) -> dict[str, Any]:
        with _SQLITE_WRITE_LOCK if self.is_sqlite else _null_ctx():
            with self.session_scope() as session:
                order = self._lock_order_row(session, order_id)
                now = utcnow()
                order.status = "PAYMENT_FAILED"
                order.updated_at = now
                self.append_audit(
                    session,
                    AUDIT_PAYMENT_FAILED,
                    order_id=order.id,
                    workflow_id=order.workflow_id,
                    actor="payment_adapter",
                    payload={"error": error},
                )
                res = session.execute(
                    select(SpendReservationRow).where(SpendReservationRow.order_id == order_id)
                ).scalar_one_or_none()
                if res is not None and res.status == "RESERVED":
                    res.status = "RELEASED"
                    res.updated_at = now
                    self.append_audit(
                        session,
                        AUDIT_RESERVATION_RELEASED,
                        order_id=order.id,
                        workflow_id=order.workflow_id,
                        actor="ledger",
                        payload={
                            "reservation_id": res.id,
                            "amount_paise": int(res.amount_paise),
                            "reason": f"Payment failure: {error}",
                        },
                    )
                return order.to_dict()

    def process_webhook_idempotent(
        self,
        *,
        event_id: str,
        event_type: str,
        order_id: str | None,
        payment_reference_id: str | None,
        payload: dict[str, Any],
        signature_valid: bool,
    ) -> dict[str, Any]:
        """Deduplicate Razorpay webhooks via unique event_id and transition order PAID at most once."""
        with _SQLITE_WRITE_LOCK if self.is_sqlite else _null_ctx():
            with self.session_scope() as session:
                existing = session.execute(
                    select(WebhookEventRow).where(WebhookEventRow.event_id == event_id)
                ).scalar_one_or_none()
                if existing is not None:
                    return {
                        "status": "duplicate",
                        "event_id": event_id,
                        "order_id": existing.order_id,
                    }

                resolved_order: OrderRow | None = None
                if order_id:
                    stmt = select(OrderRow).where(
                        (OrderRow.id == order_id)
                        | (OrderRow.workflow_id == order_id)
                        | (OrderRow.idempotency_key == order_id)
                        | (OrderRow.payment_reference_id == order_id)
                    )
                    if not self.is_sqlite:
                        stmt = stmt.with_for_update()
                    resolved_order = session.execute(stmt).scalar_one_or_none()

                wh_row = WebhookEventRow(
                    event_id=event_id,
                    event_type=event_type,
                    order_id=resolved_order.id if resolved_order else order_id,
                    signature_valid=signature_valid,
                    payload_json=json.dumps(payload, default=str),
                    processed_at=utcnow(),
                )
                session.add(wh_row)
                try:
                    session.flush()
                except IntegrityError:
                    session.rollback()
                    return {"status": "duplicate", "event_id": event_id, "order_id": order_id}

                transitioned = False
                if resolved_order is not None and event_type in {
                    "payment.captured",
                    "order.paid",
                    "payment.authorized",
                }:
                    if resolved_order.status != "PAID":
                        now = utcnow()
                        resolved_order.status = "PAID"
                        resolved_order.payment_provider = resolved_order.payment_provider or "razorpay_test"
                        if payment_reference_id:
                            resolved_order.payment_reference_id = payment_reference_id
                        resolved_order.updated_at = now
                        res = session.execute(
                            select(SpendReservationRow).where(
                                SpendReservationRow.order_id == resolved_order.id
                            )
                        ).scalar_one_or_none()
                        if res is not None:
                            res.status = "CONSUMED"
                            res.updated_at = now
                        transitioned = True

                self.append_audit(
                    session,
                    AUDIT_WEBHOOK_PROCESSED,
                    order_id=resolved_order.id if resolved_order else None,
                    workflow_id=resolved_order.workflow_id if resolved_order else None,
                    actor="razorpay_webhook",
                    payload={
                        "event_id": event_id,
                        "event_type": event_type,
                        "transitioned_to_paid": transitioned,
                        "payment_reference_id": payment_reference_id,
                    },
                )
                return {
                    "status": "processed",
                    "event_id": event_id,
                    "order_id": resolved_order.id if resolved_order else None,
                    "transitioned_to_paid": transitioned,
                }

    def get_order(self, order_id: str) -> dict[str, Any] | None:
        with self.session_scope() as session:
            row = session.execute(
                select(OrderRow).where(
                    (OrderRow.id == order_id) | (OrderRow.workflow_id == order_id)
                )
            ).scalar_one_or_none()
            return row.to_dict() if row else None

    def list_orders(self, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        with self.session_scope() as session:
            stmt = select(OrderRow).order_by(OrderRow.created_at.desc()).limit(limit)
            if status:
                stmt = stmt.where(OrderRow.status == status)
            rows = session.execute(stmt).scalars().all()
            return [r.to_dict() for r in rows]

    def list_pending_approvals(self) -> list[dict[str, Any]]:
        return self.list_orders(status="PAUSED_FOR_APPROVAL", limit=100)

    def list_audit_events(
        self,
        *,
        event_type: str | None = None,
        workflow_id: str | None = None,
        order_id: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        with self.session_scope() as session:
            stmt = select(AuditEventRow).order_by(AuditEventRow.id.desc()).limit(limit)
            if event_type:
                stmt = stmt.where(AuditEventRow.event_type == event_type)
            if workflow_id:
                stmt = stmt.where(AuditEventRow.workflow_id == workflow_id)
            if order_id:
                stmt = stmt.where(AuditEventRow.order_id == order_id)
            rows = session.execute(stmt).scalars().all()
            return [r.to_dict() for r in rows]

    def get_summary_stats(self) -> dict[str, Any]:
        with self.session_scope() as session:
            policy = session.get(PolicyConfigRow, 1)
            spent, reserved = self._compute_rolling_24h_totals(session)
            cap = int(policy.daily_cap_paise) if policy else DEFAULT_DAILY_CAP_PAISE
            daily = {
                "spent_24h_paise": spent,
                "reserved_24h_paise": reserved,
                "used_plus_reserved_paise": spent + reserved,
                "daily_cap_paise": cap,
                "remaining_paise": max(0, cap - (spent + reserved)),
            }
            orders = session.execute(select(OrderRow)).scalars().all()
            total_orders = len(orders)
            paid_orders = sum(1 for o in orders if o.status == "PAID")
            pending_approvals = sum(1 for o in orders if o.status == "PAUSED_FOR_APPROVAL")
            blocked_orders = sum(
                1 for o in orders if o.status in {"BLOCKED", "BLOCKED_BY_KILL_SWITCH"}
            )
            rejected_or_timed_out = sum(1 for o in orders if o.status in {"REJECTED", "TIMED_OUT"})
            total_audit_events = int(
                session.execute(select(func.count(AuditEventRow.id))).scalar_one() or 0
            )
            return {
                **daily,
                "total_orders": total_orders,
                "paid_orders": paid_orders,
                "pending_approvals": pending_approvals,
                "blocked_orders": blocked_orders,
                "rejected_or_timed_out": rejected_or_timed_out,
                "total_audit_events": total_audit_events,
            }

    def _lock_order_row(self, session: Session, order_id: str) -> OrderRow:
        stmt = select(OrderRow).where(OrderRow.id == order_id)
        if not self.is_sqlite:
            stmt = stmt.with_for_update()
        order = session.execute(stmt).scalar_one_or_none()
        if order is None:
            raise ValueError(f"Order not found: {order_id}")
        return order


@contextmanager
def _null_ctx() -> Iterator[None]:
    yield
