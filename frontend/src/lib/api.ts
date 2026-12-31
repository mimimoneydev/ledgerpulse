export interface Account {
  id: string;
  name: string;
  rail: string;
  currency: string;
  country: string;
  corridor: string;
  balance: number;
  initial_balance: number;
  balance_usd: number;
  single_tranche_cap: number;
  settlement_sla_minutes: number;
  fee_bps: number;
  fx_spread_bps: number;
  msisdn: string;
  is_system: boolean;
  utilization_pct: number;
  circuit_state: string;
}

export interface CircuitBreaker {
  rail: string;
  state: string;
  failure_count: number;
  success_rate_pct: number;
  avg_latency_ms: number;
  last_error: string | null;
  retry_after_seconds: number;
  requests_sampled: number;
}

export interface Tranche {
  sequence: number;
  amount: number;
  currency: string;
  amount_usd: number;
  idempotency_seed: string;
}

export interface RouteStep {
  step_id: string;
  from_account_id: string;
  to_account_id: string;
  rail: string;
  amount: number;
  currency: string;
  amount_usd: number;
  fee_usd: number;
  fx_spread_usd: number;
  effective_cost_usd: number;
  eta_minutes: number;
  tranche_count: number;
  tranche_cap: number;
  tranches: Tranche[];
  score: number;
  rationale: string;
  is_onchain: boolean;
}

export interface RouteCandidate {
  candidate_label: string;
  from_account_id: string;
  to_account_id: string;
  rail: string;
  amount_usd: number;
  fee_usd: number;
  fx_spread_usd: number;
  total_cost_usd: number;
  eta_minutes: number;
  circuit_state: string;
  eligible: boolean;
  rejection_reason: string | null;
  composite_score: number;
}

export interface LiquidityAlert {
  alert_id: string;
  severity: string;
  account_id: string;
  rail: string;
  currency: string;
  balance: number;
  balance_usd: number;
  projected_24h_outflow_usd: number;
  runway_hours: number;
  reason_code: string;
  message: string;
  recommended_topup_usd: number;
}

export interface Plan {
  plan_id: string;
  cycle_id: string;
  trigger: string;
  status: string;
  total_usd: number;
  requires_approval: boolean;
  blocked_reason: string | null;
  guardrail_flags: string[];
  routes: RouteStep[];
  alerts: LiquidityAlert[];
  comparison: RouteCandidate[];
  reasoning: string;
  external_text: string;
  admin_batch_id: string;
  approver: string | null;
  approval_role: string | null;
  approval_comment: string;
  policy_signature: string | null;
  onchain_approval_tx: string | null;
  result: Record<string, any>;
  created_at: string;
  trace_events?: TraceEvent[];
}

export interface TraceEvent {
  node: string;
  agent: string;
  phase: string;
  title: string;
  detail: string;
  latency_ms: number;
  metrics?: Record<string, any>;
  cycle_id?: string;
  plan_id?: string;
  seq?: number;
}

export interface JournalEntry {
  id: number;
  journal_group_id: string;
  plan_id: string | null;
  idempotency_key: string;
  account_id: string;
  direction: "DEBIT" | "CREDIT";
  amount: number;
  currency: string;
  counterparty_account_id: string;
  rail: string;
  reference: string;
  memo: string;
  status: string;
  prev_hash: string;
  entry_hash: string;
  created_at: string;
}

export interface AuditLog {
  id: number;
  severity: string;
  category: string;
  actor: string;
  action: string;
  detail: string;
  metadata: Record<string, any>;
  correlation_id: string;
  created_at: string;
}

export interface Dispute {
  id: string;
  transaction_ref: string;
  rail: string;
  account_id: string;
  amount: number;
  currency: string;
  status: string;
  fuzzy_score: number;
  matched_callback_ref: string | null;
  dispute_packet: Record<string, any>;
  created_at: string;
  resolved_at: string | null;
}

export interface ClockInfo {
  iso: string;
  display: string;
  weekday: string;
  mode: string;
  is_simulated: boolean;
  weekend_freeze_active: boolean;
  cutoff_imminent: boolean;
  seconds_to_weekend_cutoff: number;
  bank_status: string;
}

export interface Overview {
  accounts: Account[];
  total_usd: number;
  balances_by_currency: Record<string, number>;
  circuits: CircuitBreaker[];
  telemetry: Record<string, number | string>[];
  journals: JournalEntry[];
  audit_logs: AuditLog[];
  pending_approvals: Plan[];
  recent_plans: Plan[];
  latest_plan: Plan | null;
  disputes: Dispute[];
  open_timeouts: number;
  clock: ClockInfo;
  chaos: Record<string, any>;
  fx_rates: Record<string, number>;
  ledger_integrity: { balanced: boolean; merkle_root: string; audit_root_sha256: string; total_journal_entries: number };
  evm: Record<string, any>;
  idempotency_locks_active: number;
  active_cycle_running: boolean;
  fx_snapshot?: { rates: Record<string, number>; source: string; cached: boolean; fetched_iso?: string };
  forecast_model?: ForecastModelData;
  llm?: { provider: string; model?: string | null; mode_label: string; llm_active: boolean };
}

const BASE = process.env.NEXT_PUBLIC_API_BASE || "";

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    ...options,
    headers: { "Content-Type": "application/json", ...(options?.headers || {}) },
    cache: "no-store",
  });
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    try {
      const j = await res.json();
      msg = j.detail || msg;
    } catch {}
    throw new Error(msg);
  }
  return res.json();
}

export const api = {
  overview: () => request<Overview>("/api/overview"),
  health: () => request<Record<string, any>>("/api/health"),
  verifyLedger: () =>
    request<{
      balanced: boolean;
      hash_chain_valid: boolean;
      balances_reconciled: boolean;
      integrity_verified: boolean;
      merkle_root: string;
      audit_root_sha256: string;
      total_journal_entries: number;
      currencies: Record<string, { debits: number; credits: number; difference: number; balanced: boolean; entries: number }>;
    }>("/api/ledger/verify"),
  runCycle: (body?: { trigger?: string; target_account_id?: string; amount_usd?: number; external_text?: string }) =>
    request<{ status: string }>("/api/cycles/run", { method: "POST", body: JSON.stringify(body || {}) }),
  prepareApproval: (planId: string, approved = true) =>
    request<ApprovalPrepare>(`/api/approvals/${planId}/prepare`, { method: "POST", body: JSON.stringify({ approved }) }),
  approvePlan: (
    planId: string,
    body: { approved: boolean; comment: string; controller_address: string; signature: string; nonce: string; expires_at: number }
  ) =>
    request<{ ok: boolean; decision: string; plan: Plan; controller_role?: string; signature_verified?: boolean; onchain_approval_tx?: string | null }>(`/api/approvals/${planId}`, { method: "POST", body: JSON.stringify(body) }),
  triggerChaos: (scenario: string, body?: Record<string, any>) =>
    request<Record<string, any>>(`/api/chaos/${scenario}`, { method: "POST", body: JSON.stringify(body || {}) }),
  resetChaos: () => request<Record<string, any>>("/api/chaos/reset", { method: "POST", body: "{}" }),
  resetSimulation: () => request<Record<string, any>>("/api/simulation/reset", { method: "POST", body: "{}" }),
  replayTest: () =>
    request<Record<string, any>>("/api/idempotency/replay-test", { method: "POST", body: "{}" }),
  resetCircuit: (rail: string) => request<Record<string, any>>(`/api/circuits/${rail}/reset`, { method: "POST", body: "{}" }),
  testPolicyText: (text: string) =>
    request<Record<string, any>>("/api/policy/test-text", { method: "POST", body: JSON.stringify({ text }) }),
  disputes: () => request<Dispute[]>("/api/disputes"),
  disputeBriefUrl: (id: string) => `${BASE}/api/disputes/${id}/brief`,
  naturalDirective: (text: string, auto_execute = true) =>
    request<DirectiveResponse>("/api/directive", { method: "POST", body: JSON.stringify({ text, auto_execute }) }),
  supervisorPlan: (text: string, auto_execute = true, run_sync = false) =>
    request<SupervisorResponse>("/api/supervisor/plan", { method: "POST", body: JSON.stringify({ text, auto_execute, run_sync }) }),
  investigateDispute: (incidentId: string, auto_apply = false) =>
    request<InvestigationResponse>(`/api/disputes/${incidentId}/investigate`, { method: "POST", body: JSON.stringify({ auto_apply, use_llm: true }) }),
  runRecon: () => request<Record<string, any>>("/api/recon/run", { method: "POST", body: "{}" }),
  postWebhookSms: (body: { text: string; receipt_ref?: string; amount?: number; currency?: string }, secret: string) =>
    request<{ accepted: boolean; quarantined: boolean; message: string; recon: Record<string, any> }>("/api/webhooks/sms", {
      method: "POST", headers: { "Content-Type": "application/json", "X-Webhook-Secret": secret }, body: JSON.stringify(body),
    }),
  streamUrl: `${BASE}/api/stream`,
};

export interface ApprovalPrepare {
  plan_id: string;
  approved: boolean;
  digest: string;
  canonical_message: string;
  admin_batch_id: string;
  total_usd: number;
  allowance_usd: number;
  nonce: string;
  expires_at: number;
  chain_id: number;
  contract_address: string;
}

export interface ForecastModelData {
  model_version: string;
  explanation: string;
  accounts: Record<string, { projected_24h_usd: number; ci_low_24h_usd: number; ci_high_24h_usd: number; mape_model_pct: number; mape_naive_pct: number; real_tx_count: number }>;
  corridor_next_12h: Array<{ hour: string; forecast_outflow_usd: number; band_low: number; band_high: number }>;
}

export interface DirectiveResponse {
  accepted: boolean;
  message: string;
  directive: {
    target_account_id: string; amount_usd: number; max_total_budget_usd: number;
    prefer_non_bank: boolean; source_preference: string[]; rationale: string;
  } | null;
  guardrail_notes: string[];
  planner_mode: string;
  prompt_injection_blocked: boolean;
  execution: Record<string, any> | null;
}


export interface SupervisorToolCall {
  tool: string;
  args: Record<string, any>;
  ok: boolean;
  latency_ms: number;
  summary: string;
}

export interface SupervisorResponse {
  accepted: boolean;
  message: string;
  directive: DirectiveResponse["directive"];
  guardrail_notes: string[];
  planner_mode: string;
  prompt_injection_blocked: boolean;
  tool_calls: SupervisorToolCall[];
  execution: Record<string, any> | null;
  llm?: Record<string, any>;
}

export interface InvestigationVerdict {
  action: "MATCH" | "ESCALATE" | "REFUND";
  matched_receipt_id: number | null;
  confidence: number;
  rationale: string;
  evidence: string[];
}

export interface InvestigationResponse {
  incident_id: string;
  verdict: InvestigationVerdict;
  verdict_source: string;
  planner_mode: string;
  llm_used: boolean;
  fallback_reason?: string | null;
  deterministic_score: number;
  matched_receipt_id?: number | null;
  matched_receipt_ref?: string | null;
  candidates: Array<Record<string, any>>;
  applied: boolean;
  apply_reason: string;
  latency_ms: number;
  incident_status?: string | null;
  incident?: Dispute | null;
}
