"""Strict Pydantic v2 schemas for API responses, agent tool calls, and policy guardrails."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Direction = Literal["DEBIT", "CREDIT"]


class AccountOut(BaseModel):
    id: str
    name: str
    rail: str
    currency: str
    country: str
    corridor: str
    balance: float
    initial_balance: float
    balance_usd: float
    single_tranche_cap: float
    settlement_sla_minutes: float
    fee_bps: int
    fx_spread_bps: int
    msisdn: str
    is_system: bool = False
    utilization_pct: float = 0.0
    circuit_state: str = "CLOSED"
    updated_at: str = ""


class LiquidityAlert(BaseModel):
    alert_id: str
    severity: Literal["CRITICAL", "HIGH", "MEDIUM", "INFO"]
    account_id: str
    rail: str
    currency: str
    balance: float
    balance_usd: float
    projected_24h_outflow_usd: float
    runway_hours: float
    reason_code: str
    message: str
    recommended_topup_usd: float = Field(default=0.0, ge=0.0)


class TrancheOut(BaseModel):
    sequence: int = Field(ge=1)
    amount: float = Field(gt=0)
    currency: str
    amount_usd: float = Field(gt=0)
    idempotency_seed: str


class RouteStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step_id: str
    from_account_id: str
    to_account_id: str
    rail: str
    amount: float = Field(gt=0)
    currency: str
    amount_usd: float = Field(gt=0)
    fee_usd: float = Field(ge=0)
    fx_spread_usd: float = Field(ge=0)
    effective_cost_usd: float = Field(ge=0)
    eta_minutes: float = Field(ge=0)
    tranche_count: int = Field(ge=1)
    tranche_cap: float = Field(gt=0)
    tranches: list[TrancheOut] = Field(min_length=1)
    score: float = 0.0
    rationale: str = ""
    is_onchain: bool = False

    @model_validator(mode="after")
    def validate_tranche_exactness(self) -> "RouteStep":
        t_sum = round(sum(t.amount for t in self.tranches), 6)
        t_usd_sum = round(sum(t.amount_usd for t in self.tranches), 2)
        if len(self.tranches) != self.tranche_count:
            raise ValueError(f"tranche_count {self.tranche_count} != len(tranches) {len(self.tranches)}")
        if abs(t_sum - round(self.amount, 6)) > 1e-4:
            raise ValueError(f"Tranche amounts sum {t_sum} != route amount {self.amount} (silent loss/overflow forbidden)")
        if abs(t_usd_sum - self.amount_usd) > 1e-4:
            raise ValueError(f"Tranche USD sum {t_usd_sum} != route amount_usd {self.amount_usd}")
        for t in self.tranches:
            if t.amount > self.tranche_cap + 1e-6:
                raise ValueError(f"Tranche {t.sequence} amount {t.amount} exceeds cap {self.tranche_cap}")
        return self


class RouteCandidate(BaseModel):
    candidate_label: str
    from_account_id: str
    to_account_id: str
    rail: str
    amount_usd: float
    fee_usd: float
    fx_spread_usd: float
    total_cost_usd: float
    eta_minutes: float
    circuit_state: str
    eligible: bool
    rejection_reason: str | None = None
    composite_score: float


class PolicyDecisionOut(BaseModel):
    model_config = ConfigDict(extra="ignore")

    allowed: bool
    blocked: bool
    requires_human_approval: bool
    total_usd: float
    threshold_usd: float
    guardrail_flags: list[str] = Field(default_factory=list)
    sanitized_text: str = ""
    reasons: list[str] = Field(default_factory=list)
    policy_rule_version: str = "LP-POLICY-v2.4"
    sanitization: dict[str, Any] = Field(default_factory=dict)


class PlanOut(BaseModel):
    model_config = ConfigDict(extra="ignore")

    plan_id: str
    cycle_id: str
    trigger: str
    status: str
    total_usd: float
    requires_approval: bool
    blocked_reason: str | None = None
    guardrail_flags: list[str] = Field(default_factory=list)
    routes: list[RouteStep] = Field(default_factory=list)
    alerts: list[LiquidityAlert] = Field(default_factory=list)
    comparison: list[RouteCandidate] = Field(default_factory=list)
    reasoning: str = ""
    external_text: str = ""
    admin_batch_id: str = ""
    approver: str | None = None
    approval_role: str | None = None
    approval_comment: str = ""
    policy_signature: str | None = None
    onchain_approval_tx: str | None = None
    result: dict[str, Any] = Field(default_factory=dict)
    created_at: str


class JournalEntryOut(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: int
    journal_group_id: str
    plan_id: str | None
    idempotency_key: str
    account_id: str
    direction: Direction
    amount: float
    currency: str
    counterparty_account_id: str
    rail: str
    reference: str
    memo: str
    status: str
    prev_hash: str
    entry_hash: str
    created_at: str


class AuditLogOut(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: int
    severity: str
    category: str
    actor: str
    action: str
    detail: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    correlation_id: str
    created_at: str


class DisputeOut(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str
    transaction_ref: str
    rail: str
    account_id: str
    amount: float
    currency: str
    status: str
    fuzzy_score: float
    matched_callback_ref: str | None
    dispute_packet: dict[str, Any] = Field(default_factory=dict)
    created_at: str
    resolved_at: str | None = None


class ApprovalPrepareRequest(BaseModel):
    approved: bool = True


class ApprovalPrepareOut(BaseModel):
    plan_id: str
    approved: bool
    digest: str
    canonical_message: str
    admin_batch_id: str
    total_usd: float
    allowance_usd: float
    nonce: str
    expires_at: int
    chain_id: int
    contract_address: str


class ApprovalSubmitRequest(BaseModel):
    """Client signs `digest` locally with controller's secp256k1 key — role is NEVER trusted from body."""

    model_config = ConfigDict(extra="forbid")

    approved: bool = True
    comment: str = Field(default="", max_length=240)
    controller_address: str = Field(min_length=42, max_length=42)
    signature: str = Field(min_length=132, max_length=140)
    nonce: str
    expires_at: int


class ApprovalDecisionOut(BaseModel):
    ok: bool
    decision: str
    message: str = ""
    controller_role: str = ""
    signature_verified: bool = False
    onchain_approval_tx: str | None = None
    plan: PlanOut


class CycleRunRequest(BaseModel):
    trigger: str = "AUTONOMOUS_CYCLE"
    target_account_id: str | None = None
    amount_usd: float | None = Field(default=None, ge=1.0)
    external_text: str | None = Field(default=None, max_length=5000)
    directive_constraints: dict[str, Any] | None = None


class CycleRunAccepted(BaseModel):
    status: str
    trigger: str


class ChaosRequest(BaseModel):
    model_config = ConfigDict(extra="allow")
    mode: str | None = None
    auto_run: bool = True
    text: str | None = None


class PolicyTextRequest(BaseModel):
    text: str = Field(default="", max_length=10_000)


class TraceEvent(BaseModel):
    node: str
    agent: str
    phase: Literal["start", "thought", "tool", "guardrail", "complete", "error", "loop"]
    title: str
    detail: str
    latency_ms: float = 0.0
    metrics: dict[str, Any] = Field(default_factory=dict)


class TreasuryDirective(BaseModel):
    """Strict validated LLM/parser directive — never contains raw wallet addresses or policy bypass flags."""
    model_config = ConfigDict(extra="forbid")

    target_account_id: str = Field(min_length=1, max_length=32)
    amount_usd: float = Field(gt=0, le=100_000)
    max_total_budget_usd: float = Field(gt=0, le=250_000)
    prefer_non_bank: bool = True
    source_preference: list[str] = Field(default_factory=list, max_length=5)
    rationale: str = Field(default="", max_length=400)

    @model_validator(mode="after")
    def budget_covers_amount(self) -> "TreasuryDirective":
        if self.max_total_budget_usd < self.amount_usd:
            self.max_total_budget_usd = self.amount_usd
        return self


class DirectiveRequest(BaseModel):
    text: str = Field(min_length=3, max_length=1000)
    auto_execute: bool = True


class DirectiveResponse(BaseModel):
    accepted: bool
    message: str
    directive: TreasuryDirective | None = None
    guardrail_notes: list[str] = Field(default_factory=list)
    planner_mode: str = "deterministic_parser"
    prompt_injection_blocked: bool = False
    execution: dict[str, Any] | None = None


class WebhookSmsRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    text: str = Field(min_length=1, max_length=5000)
    receipt_ref: str | None = Field(default=None, max_length=96)
    expected_ref: str | None = Field(default=None, max_length=96)
    amount: float | None = Field(default=None, gt=0)
    currency: str = Field(default="UGX", max_length=8)
    rail: str = Field(default="MTN_MOMO", max_length=40)
    sender_msisdn: str = Field(default="USSD-CALLBACK", max_length=64)


class WebhookResponse(BaseModel):
    accepted: bool
    quarantined: bool = False
    receipt_id: int | None = None
    message: str = ""
    recon: dict[str, Any] = Field(default_factory=dict)


class SupervisorRequest(BaseModel):
    text: str = Field(min_length=3, max_length=1000)
    auto_execute: bool = True
    run_sync: bool = False


class SupervisorResponse(BaseModel):
    accepted: bool
    message: str
    directive: TreasuryDirective | None = None
    guardrail_notes: list[str] = Field(default_factory=list)
    planner_mode: str = "deterministic_tool_planner"
    prompt_injection_blocked: bool = False
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    execution: dict[str, Any] | None = None
    llm: dict[str, Any] = Field(default_factory=dict)


class InvestigationRequest(BaseModel):
    auto_apply: bool = False
    use_llm: bool = True
