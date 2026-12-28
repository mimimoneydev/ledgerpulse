"""SQLAlchemy ORM models for LedgerPulse's immutable ledger and orchestration audit trail."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Account(Base):
    __tablename__ = "accounts"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    rail: Mapped[str] = mapped_column(String(40), index=True, nullable=False)
    currency: Mapped[str] = mapped_column(String(8), index=True, nullable=False)
    country: Mapped[str] = mapped_column(String(48), nullable=False, default="")
    corridor: Mapped[str] = mapped_column(String(16), nullable=False, default="UG")
    balance: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    initial_balance: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    single_tranche_cap: Mapped[float] = mapped_column(Float, nullable=False)
    settlement_sla_minutes: Mapped[float] = mapped_column(Float, nullable=False, default=2.0)
    fee_bps: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    fx_spread_bps: Mapped[int] = mapped_column(Integer, nullable=False, default=50)
    msisdn: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    is_system: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class JournalEntry(Base):
    __tablename__ = "journal_entries"
    __table_args__ = (
        Index("ix_journal_currency_direction", "currency", "direction"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    journal_group_id: Mapped[str] = mapped_column(String(48), index=True, nullable=False)
    plan_id: Mapped[str | None] = mapped_column(String(48), index=True, nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    account_id: Mapped[str] = mapped_column(String(32), ForeignKey("accounts.id"), nullable=False)
    direction: Mapped[str] = mapped_column(String(8), nullable=False)  # DEBIT | CREDIT
    amount: Mapped[float] = mapped_column(Float, nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False)
    counterparty_account_id: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    rail: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    reference: Mapped[str] = mapped_column(String(96), nullable=False)
    memo: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="POSTED")
    prev_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    entry_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class PaymentTransaction(Base):
    __tablename__ = "payment_transactions"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_payment_idempotency_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    idempotency_key: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    plan_id: Mapped[str] = mapped_column(String(48), index=True, nullable=False)
    batch_id: Mapped[str] = mapped_column(String(48), nullable=False)
    from_account_id: Mapped[str] = mapped_column(String(32), nullable=False)
    to_account_id: Mapped[str] = mapped_column(String(32), nullable=False)
    amount: Mapped[float] = mapped_column(Float, nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False)
    amount_usd: Mapped[float] = mapped_column(Float, nullable=False)
    fee_amount: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    rail: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)  # SETTLED | AMBIGUOUS_TIMEOUT | FAILED | DUPLICATE_BLOCKED
    external_ref: Mapped[str] = mapped_column(String(96), nullable=False)
    tx_hash: Mapped[str | None] = mapped_column(String(80), nullable=True)
    on_chain: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    latency_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    note: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class RebalancePlan(Base):
    __tablename__ = "rebalance_plans"

    plan_id: Mapped[str] = mapped_column(String(48), primary_key=True)
    cycle_id: Mapped[str] = mapped_column(String(48), index=True, nullable=False)
    trigger: Mapped[str] = mapped_column(String(48), nullable=False, default="AUTONOMOUS_CYCLE")
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="PROPOSED")
    total_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    requires_approval: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    blocked_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    guardrail_flags: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    routes_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    alerts_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    comparison_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    reasoning: Mapped[str] = mapped_column(Text, nullable=False, default="")
    external_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    admin_batch_id: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    approver: Mapped[str | None] = mapped_column(String(96), nullable=True)
    approval_role: Mapped[str | None] = mapped_column(String(48), nullable=True)
    approval_comment: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    policy_signature: Mapped[str | None] = mapped_column(String(80), nullable=True)
    onchain_approval_tx: Mapped[str | None] = mapped_column(String(80), nullable=True)
    result_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    severity: Mapped[str] = mapped_column(String(16), nullable=False, default="INFO")
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    actor: Mapped[str] = mapped_column(String(40), nullable=False)
    action: Mapped[str] = mapped_column(String(96), nullable=False)
    detail: Mapped[str] = mapped_column(Text, nullable=False)
    metadata_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    correlation_id: Mapped[str] = mapped_column(String(48), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class Incident(Base):
    """Reconciliation incident & auto-generated telco DisputePacket."""

    __tablename__ = "incidents"

    id: Mapped[str] = mapped_column(String(48), primary_key=True)
    transaction_ref: Mapped[str] = mapped_column(String(96), index=True, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(64), nullable=False)
    rail: Mapped[str] = mapped_column(String(40), nullable=False)
    account_id: Mapped[str] = mapped_column(String(32), nullable=False)
    amount: Mapped[float] = mapped_column(Float, nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="AMBIGUOUS_TIMEOUT")
    fuzzy_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    matched_callback_ref: Mapped[str | None] = mapped_column(String(96), nullable=True)
    dispute_packet_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ReconReceipt(Base):
    """Simulated or real USSD / telco webhook receipts available for fuzzy reconciliation."""

    __tablename__ = "recon_receipts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    receipt_ref: Mapped[str] = mapped_column(String(96), index=True, nullable=False)
    expected_ref: Mapped[str] = mapped_column(String(96), nullable=False)
    rail: Mapped[str] = mapped_column(String(40), nullable=False)
    amount: Mapped[float] = mapped_column(Float, nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source: Mapped[str] = mapped_column(String(24), nullable=False, default="USSD_SIM")
    matched: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    quarantined: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
