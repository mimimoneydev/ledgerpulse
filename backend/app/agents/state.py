"""TypedDict LangGraph state with append-only execution trace and guardrail flags."""
from __future__ import annotations

import operator
from typing import Annotated, Any, Optional, TypedDict


class TreasuryState(TypedDict, total=False):
    cycle_id: str
    plan_id: str
    trigger: str
    target_account_id: Optional[str]
    amount_usd: Optional[float]
    external_text: str
    start_at: str

    trace: Annotated[list[dict[str, Any]], operator.add]

    alerts: list[dict[str, Any]]
    forecast_summary: str
    routes: list[dict[str, Any]]
    comparison: list[dict[str, Any]]
    total_usd: float
    routing_reasoning: str

    guardrail_flags: list[str]
    policy_decision: dict[str, Any]
    status: str
    admin_batch_id: str

    execution_results: list[dict[str, Any]]
    execution_summary: dict[str, Any]
    recon_results: dict[str, Any]
    cyclic_loop_count: int
    should_cyclic_loop: bool

    # Human-in-the-loop approval fields (populated only via verified Command(resume=...))
    human_approved: bool
    onchain_preapproved: bool
    controller_address: str
    approval_signature: str
    onchain_approval_tx: str
    rejection_reason: str
    directive_constraints: dict[str, Any]
    forecast_model_meta: dict[str, Any]
