"""Shared model -> dict serializers for REST and SSE payloads."""
from __future__ import annotations

import json

from .config import FX_RATES_PER_USD
from .database import to_usd
from .models import Account, AuditLog, Incident, JournalEntry, RebalancePlan


def account_to_dict(a: Account, cb_state: str = "CLOSED") -> dict:
    rate = FX_RATES_PER_USD.get(a.currency, 1.0)
    bal_usd = a.balance / rate
    denom = max(a.initial_balance, 1.0)
    return {
        "id": a.id,
        "name": a.name,
        "rail": a.rail,
        "currency": a.currency,
        "country": a.country,
        "corridor": a.corridor,
        "balance": round(a.balance, 4),
        "initial_balance": a.initial_balance,
        "balance_usd": round(bal_usd, 2),
        "single_tranche_cap": a.single_tranche_cap,
        "settlement_sla_minutes": a.settlement_sla_minutes,
        "fee_bps": a.fee_bps,
        "fx_spread_bps": a.fx_spread_bps,
        "msisdn": a.msisdn,
        "is_system": a.is_system,
        "utilization_pct": round(min(100.0, (a.balance / denom) * 100.0), 1),
        "circuit_state": cb_state,
        "updated_at": a.updated_at.isoformat() if a.updated_at else "",
    }


def journal_to_dict(e: JournalEntry) -> dict:
    return {
        "id": e.id,
        "journal_group_id": e.journal_group_id,
        "plan_id": e.plan_id,
        "idempotency_key": e.idempotency_key,
        "account_id": e.account_id,
        "direction": e.direction,
        "amount": e.amount,
        "currency": e.currency,
        "counterparty_account_id": e.counterparty_account_id,
        "rail": e.rail,
        "reference": e.reference,
        "memo": e.memo,
        "status": e.status,
        "prev_hash": e.prev_hash,
        "entry_hash": e.entry_hash,
        "created_at": e.created_at.isoformat() if e.created_at else "",
    }


def audit_to_dict(a: AuditLog) -> dict:
    try:
        meta = json.loads(a.metadata_json or "{}")
    except Exception:
        meta = {}
    return {
        "id": a.id,
        "severity": a.severity,
        "category": a.category,
        "actor": a.actor,
        "action": a.action,
        "detail": a.detail,
        "metadata": meta,
        "correlation_id": a.correlation_id,
        "created_at": a.created_at.isoformat() if a.created_at else "",
    }


def plan_to_dict(p: RebalancePlan) -> dict:
    def _load(raw: str, default):
        try:
            return json.loads(raw) if raw else default
        except Exception:
            return default

    return {
        "plan_id": p.plan_id,
        "cycle_id": p.cycle_id,
        "trigger": p.trigger,
        "status": p.status,
        "total_usd": p.total_usd,
        "requires_approval": p.requires_approval,
        "blocked_reason": p.blocked_reason,
        "guardrail_flags": _load(p.guardrail_flags, []),
        "routes": _load(p.routes_json, []),
        "alerts": _load(p.alerts_json, []),
        "comparison": _load(p.comparison_json, []),
        "reasoning": p.reasoning,
        "external_text": p.external_text,
        "admin_batch_id": p.admin_batch_id,
        "approver": p.approver,
        "approval_role": p.approval_role,
        "approval_comment": p.approval_comment,
        "policy_signature": p.policy_signature,
        "onchain_approval_tx": p.onchain_approval_tx,
        "result": _load(p.result_json, {}),
        "created_at": p.created_at.isoformat() if p.created_at else "",
    }


def dispute_to_dict(i: Incident) -> dict:
    try:
        pkt = json.loads(i.dispute_packet_json or "{}")
    except Exception:
        pkt = {}
    return {
        "id": i.id,
        "transaction_ref": i.transaction_ref,
        "rail": i.rail,
        "account_id": i.account_id,
        "amount": i.amount,
        "currency": i.currency,
        "status": i.status,
        "fuzzy_score": i.fuzzy_score,
        "matched_callback_ref": i.matched_callback_ref,
        "dispute_packet": pkt,
        "created_at": i.created_at.isoformat() if i.created_at else "",
        "resolved_at": i.resolved_at.isoformat() if i.resolved_at else None,
    }
