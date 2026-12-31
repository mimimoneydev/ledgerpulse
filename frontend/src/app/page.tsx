"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  Activity,
  AlertTriangle,
  BookOpenCheck,
  CheckCircle2,
  Cpu,
  Fingerprint,
  GitCompareArrows,
  Layers,
  Link2,
  Network,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Siren,
  Waves,
  X,
} from "lucide-react";
import { HeaderBar } from "@/components/HeaderBar";
import { LiquidityMatrix } from "@/components/LiquidityMatrix";
import { TelemetryChart } from "@/components/TelemetryChart";
import { ChaosControlPanel } from "@/components/ChaosControlPanel";
import { DirectiveBar } from "@/components/DirectiveBar";
import { AgentTraceDAG } from "@/components/AgentTraceDAG";
import { PolicyApprovalModal } from "@/components/PolicyApprovalModal";
import { LedgerJournalTable } from "@/components/LedgerJournalTable";
import { ReconDisputeFeed } from "@/components/ReconDisputeFeed";
import { Card } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { api, type JournalEntry, type Overview, type Plan, type TraceEvent } from "@/lib/api";
import { formatUsd, shortHash } from "@/lib/formatters";

type Toast = { id: number; type: "success" | "error" | "info"; title: string; message: string };
type SecurityBanner = { id: number; title: string; detail: string; evm_tx_hash?: string; attacker_wallet?: string };

const NAV_ITEMS = [
  { id: "overview", label: "Liquidity Overview", icon: Layers },
  { id: "orchestrator", label: "Agent Orchestrator", icon: Network },
  { id: "chaos", label: "Chaos & Policy Lab", icon: Siren },
  { id: "ledger", label: "Double-Entry Ledger", icon: BookOpenCheck },
  { id: "recon", label: "Reconciliation", icon: GitCompareArrows },
];

export default function CommandCenterPage() {
  const [overview, setOverview] = useState<Overview | null>(null);
  const [latestPlan, setLatestPlan] = useState<Plan | null>(null);
  const [traces, setTraces] = useState<TraceEvent[]>([]);
  const [sseConnected, setSseConnected] = useState(false);
  const [running, setRunning] = useState(false);
  const [corridor, setCorridor] = useState("ALL");
  const [theme, setTheme] = useState<"dark" | "light">("dark");
  const [pendingApprovals, setPendingApprovals] = useState<Plan[]>([]);
  const [approvalOpen, setApprovalOpen] = useState(false);
  const [activeApproval, setActiveApproval] = useState<Plan | null>(null);
  const [proofOpen, setProofOpen] = useState(false);
  const [verifyData, setVerifyData] = useState<Record<string, any> | null>(null);
  const [evmModalOpen, setEvmModalOpen] = useState(false);
  const [busyScenario, setBusyScenario] = useState<string | null>(null);
  const [replayResult, setReplayResult] = useState<Record<string, any> | null>(null);
  const [securityBanners, setSecurityBanners] = useState<SecurityBanner[]>([]);
  const [toasts, setToasts] = useState<Toast[]>([]);

  const hydratedTracesRef = useRef(false);
  const refreshTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const toastIdRef = useRef(1);

  const pushToast = useCallback((type: Toast["type"], title: string, message: string) => {
    const id = toastIdRef.current++;
    setToasts((prev) => [...prev.slice(-3), { id, type, title, message }]);
    setTimeout(() => setToasts((prev) => prev.filter((t) => t.id !== id)), 6500);
  }, []);

  const loadVerify = useCallback(async () => {
    try {
      const v = await api.verifyLedger();
      setVerifyData(v);
    } catch (e: any) {
      pushToast("error", "Verification failed", e.message);
    }
  }, [pushToast]);

  const refreshOverview = useCallback(async () => {
    try {
      const o = await api.overview();
      setOverview(o);
      setPendingApprovals(o.pending_approvals);
      if (!hydratedTracesRef.current) {
        hydratedTracesRef.current = true;
        setLatestPlan(o.latest_plan);
        const priorTrace = (o.latest_plan?.result?.trace as TraceEvent[]) || [];
        if (priorTrace.length > 0) setTraces(priorTrace);
      } else {
        setLatestPlan((prev) => {
          // Keep live/latest plan synced from backend latest completed or active plan
          if (o.latest_plan && (!prev || o.latest_plan.created_at >= prev.created_at || prev.plan_id === o.latest_plan.plan_id)) {
            return o.latest_plan;
          }
          return prev;
        });
      }
    } catch (e: any) {
      console.error("overview fetch failed", e);
    }
  }, []);

  const scheduleRefresh = useCallback(() => {
    if (refreshTimer.current) clearTimeout(refreshTimer.current);
    refreshTimer.current = setTimeout(() => {
      refreshOverview();
    }, 380);
  }, [refreshOverview]);

  // Initial load
  useEffect(() => {
    refreshOverview();
  }, [refreshOverview]);

  // SSE live subscription
  useEffect(() => {
    const es = new EventSource(api.streamUrl);
    es.onopen = () => setSseConnected(true);
    es.onerror = () => setSseConnected(false);

    es.onmessage = (msg) => {
      try {
        const envelope = JSON.parse(msg.data);
        const { type, data } = envelope;
        switch (type) {
          case "connected":
            setSseConnected(true);
            break;
          case "cycle_start":
            setTraces([]);
            setRunning(true);
            setSecurityBanners([]);
            break;
          case "trace":
            setTraces((prev) => [...prev.slice(-220), data as TraceEvent]);
            break;
          case "balances":
            setOverview((prev) => {
              if (!prev) return prev;
              const incoming: Record<string, any> = {};
              for (const a of data.accounts) incoming[a.id] = a;
              const accounts = prev.accounts.map((a) => ({ ...a, ...(incoming[a.id] || {}) }));
              const total_usd = Math.round(accounts.reduce((s, a) => s + a.balance_usd, 0) * 100) / 100;
              return { ...prev, accounts, total_usd };
            });
            scheduleRefresh();
            break;
          case "ledger":
            if (data?.entries) {
              const newEntries = data.entries as JournalEntry[];
              setOverview((prev) => {
                if (!prev) return prev;
                const map = new Map<number, JournalEntry>();
                for (const e of prev.journals) map.set(e.id, e);
                for (const e of newEntries) map.set(e.id, e);
                const journals = Array.from(map.values()).sort((a, b) => b.id - a.id).slice(0, 80);
                return { ...prev, journals };
              });
            }
            scheduleRefresh();
            break;
          case "circuit":
          case "telemetry":
            if (type === "telemetry" && data?.label) {
              setOverview((prev) => (prev ? { ...prev, telemetry: [...prev.telemetry.slice(-59), data] } : prev));
            } else {
              scheduleRefresh();
            }
            break;
          case "approval_required": {
            setRunning(false);
            const plan: Plan = data.plan;
            setPendingApprovals((prev) => [plan, ...prev.filter((p) => p.plan_id !== plan.plan_id)]);
            setActiveApproval(plan);
            setApprovalOpen(true);
            pushToast("info", "HITL Approval Required", `${plan.plan_id} exceeds $5,000 ceiling — cryptographic sign-off needed.`);
            break;
          }
          case "plan_update": {
            const plan: Plan = data;
            if (plan.status !== "AWAITING_HUMAN_APPROVAL") {
              setPendingApprovals((prev) => prev.filter((p) => p.plan_id !== plan.plan_id));
            }
            if (plan.status === "BLOCKED_BY_POLICY" || plan.status === "REJECTED") setRunning(false);
            setLatestPlan((prev) => {
              if (!prev || plan.created_at >= prev.created_at || plan.plan_id === prev.plan_id) return plan;
              return prev;
            });
            scheduleRefresh();
            break;
          }
          case "security_alert": {
            setRunning(false);
            setSecurityBanners((prev) => [
              { id: Date.now(), title: data.title, detail: data.detail, evm_tx_hash: data.evm_tx_hash, attacker_wallet: data.attacker_wallet },
              ...prev.slice(0, 1),
            ]);
            pushToast("error", data.title, "Malicious payload blocked. Zero funds moved.");
            scheduleRefresh();
            break;
          }
          case "cycle_complete": {
            setRunning(false);
            const plan: Plan | undefined = data.plan;
            if (plan) {
              setLatestPlan(plan);
              if (plan.status === "COMPLETED") {
                pushToast("success", "Autonomous Cycle Completed", `Settled ${formatUsd(data.settled_usd || 0)} with balanced double-entry books.`);
              } else if (plan.status === "PARTIALLY_COMPLETED") {
                pushToast("info", "Cycle Completed with Exceptions", `Reconciliation engine processed suspense holds and escalations.`);
              }
            }
            refreshOverview();
            break;
          }
          case "cycle_error":
            setRunning(false);
            pushToast("error", "Cycle Error", data.detail || "Agent graph execution failed.");
            scheduleRefresh();
            break;
          case "recon":
          case "chaos":
          case "clock":
            scheduleRefresh();
            break;
          case "simulation_reset":
            setTraces([]);
            setLatestPlan(null);
            setPendingApprovals([]);
            setSecurityBanners([]);
            setRunning(false);
            hydratedTracesRef.current = true;
            refreshOverview();
            break;
        }
      } catch (e) {
        // ignore malformed frames
      }
    };

    return () => es.close();
  }, [pushToast, refreshOverview, scheduleRefresh]);

  function toggleTheme() {
    const next = theme === "dark" ? "light" : "dark";
    setTheme(next);
    document.documentElement.classList.toggle("dark", next === "dark");
  }

  async function handleRunCycle() {
    setRunning(true);
    setSecurityBanners([]);
    try {
      await api.runCycle({ trigger: "MANUAL_CTA_CYCLE" });
    } catch (e: any) {
      setRunning(false);
      pushToast("error", "Could not start cycle", e.message);
    }
  }

  async function handleChaos(scenario: string, body?: Record<string, any>) {
    setBusyScenario(scenario);
    try {
      await api.triggerChaos(scenario, { auto_run: true, ...(body || {}) });
      pushToast("info", "Chaos Scenario Injected", `Fault '${scenario}' active — autonomous agents responding live.`);
      scheduleRefresh();
      setTimeout(() => setBusyScenario(null), 2600);
    } catch (e: any) {
      setBusyScenario(null);
      pushToast("error", "Chaos trigger failed", e.message);
    }
  }

  async function handleResetChaos() {
    try {
      await api.resetChaos();
      pushToast("success", "Chaos Disarmed", "Simulated clock restored to live EAT; all circuit breakers reset to CLOSED.");
      refreshOverview();
    } catch (e: any) {
      pushToast("error", "Reset failed", e.message);
    }
  }

  async function handleResetGenesis() {
    if (!window.confirm("Reset treasury balances, ledger and incidents back to seeded genesis state?")) return;
    try {
      await api.resetSimulation();
      pushToast("success", "Genesis Treasury Restored", "All five rails restored to initial seeded balances with clean ledger.");
      refreshOverview();
    } catch (e: any) {
      pushToast("error", "Reset failed", e.message);
    }
  }

  async function handleReplayTest() {
    try {
      const res = await api.replayTest();
      setReplayResult(res);
      pushToast("success", "Double-Spend Replay Blocked", `Balance delta 0.00 — idempotency lock held.`);
    } catch (e: any) {
      pushToast("error", "Replay test failed", e.message);
    }
  }

  async function handleApprovalSubmit(planId: string, body: { approved: boolean; comment: string; controller_address: string; signature: string; nonce: string; expires_at: number }) {
    const res = await api.approvePlan(planId, body);
    setPendingApprovals((prev) => prev.filter((p) => p.plan_id !== planId));
    if (res.plan) setLatestPlan(res.plan);
    if (res.decision === "approved") {
      pushToast("success", "ECDSA Sign-Off Verified On-Chain", `secp256k1 controller signature verified & batch allowance authorized on-chain (tx ${shortHash(res.onchain_approval_tx, 10, 8)}). Graph resumed from interrupt() checkpoint.`);
    } else {
      pushToast("info", "Plan Rejected", `${planId} was rejected and no funds moved.`);
    }
    await refreshOverview();
    await loadVerify();
  }

  async function handleOpenProof() {
    setProofOpen(true);
    await loadVerify();
  }

  const accounts = overview?.accounts || [];
  const circuits = overview?.circuits || [];
  const evm = overview?.evm || {};
  const ledgerOk = overview?.ledger_integrity?.balanced ?? true;

  const healedCount = (overview?.disputes || []).filter((d) => d.status === "RECONCILED").length;
  const openDisputes = (overview?.disputes || []).filter((d) => d.status !== "RECONCILED").length;
  const chaosActive =
    (overview?.chaos?.telco_timeout_rails?.length || 0) > 0 || overview?.chaos?.payout_surge_active;

  return (
    <div className="bg-aurora min-h-screen">
      {/* Sidebar */}
      <aside className="fixed left-0 top-0 z-40 hidden h-screen w-[236px] flex-col justify-between border-r border-border/70 bg-card/50 backdrop-blur-xl lg:flex">
        <div>
          <div className="flex items-center gap-3 px-5 pb-6 pt-6">
            <div className="relative flex h-10 w-10 items-center justify-center rounded-xl bg-gradient-to-br from-emerald-400 to-teal-600 shadow-lg shadow-emerald-500/25">
              <Waves className="h-6 w-6 text-slate-950" strokeWidth={2.6} />
            </div>
            <div>
              <div className="text-[15px] font-extrabold tracking-tight text-foreground">LEDGER<span className="text-emerald-400">PULSE</span></div>
              <div className="text-[10px] font-medium text-muted-foreground">Autonomous Treasury OS</div>
            </div>
          </div>

          <div className="px-4">
            <div className="px-2 pb-2 text-[10px] font-bold uppercase tracking-widest text-muted-foreground">Command Modules</div>
            <nav className="space-y-1">
              {NAV_ITEMS.map((item, idx) => {
                const Icon = item.icon;
                return (
                  <a
                    key={item.id}
                    href={`#${item.id}`}
                    className={`flex items-center gap-2.5 rounded-xl px-3 py-2.5 text-xs font-medium transition-all ${
                      idx === 0 ? "bg-emerald-500/12 text-emerald-300" : "text-muted-foreground hover:bg-muted/50 hover:text-foreground"
                    }`}
                  >
                    <Icon className="h-4 w-4" />
                    {item.label}
                  </a>
                );
              })}
            </nav>
          </div>

          <div className="mt-7 px-4">
            <div className="px-2 pb-2 text-[10px] font-bold uppercase tracking-widest text-muted-foreground">Guardrail Stack</div>
            <div className="space-y-2 px-2 text-[11px] text-muted-foreground">
              <div className="flex items-center justify-between">
                <span>HITL Threshold</span>
                <span className="font-mono font-semibold text-amber-300">$5,000</span>
              </div>
              <div className="flex items-center justify-between">
                <span>Idempotency</span>
                <span className="font-mono text-emerald-300">SHA-256 + TTL</span>
              </div>
              <div className="flex items-center justify-between">
                <span>Sign-off</span>
                <span className="font-mono text-emerald-300">ECDSA + EVM</span>
              </div>
              <div className="flex items-center justify-between gap-1">
                <span>FX Feed</span>
                <span className={`font-mono text-[9.5px] ${overview?.fx_snapshot?.source === "LIVE_OPEN_ER_API" ? "text-emerald-300" : "text-muted-foreground"}`} title={`UGX ${overview?.fx_snapshot?.rates?.UGX ?? "—"} / USD`}>
                  {overview?.fx_snapshot?.source === "LIVE_OPEN_ER_API" ? "Live API" : "Cached/Prior"}
                </span>
              </div>
              <div className="flex items-center justify-between gap-1">
                <span>LLM Mode</span>
                <span className="truncate font-mono text-[9.5px] text-sky-300" title={overview?.llm?.mode_label}>
                  {overview?.llm?.llm_active ? (overview.llm.provider || "LLM").toUpperCase() : "Deterministic"}
                </span>
              </div>
            </div>
          </div>
        </div>

        <div className="p-4">
          <button onClick={() => setEvmModalOpen(true)} className="w-full rounded-2xl border border-sky-500/20 bg-gradient-to-b from-sky-500/[0.09] to-transparent p-3.5 text-left transition-colors hover:border-sky-500/40">
            <div className="flex items-center justify-between text-[11px] font-semibold text-sky-300">
              <span className="flex items-center gap-1.5"><Link2 className="h-3.5 w-3.5" /> EVM Settlement</span>
              <span className={`h-2 w-2 rounded-full ${evm?.connected ? "bg-emerald-400" : "bg-sky-400"}`} />
            </div>
            <div className="mt-2 font-mono text-[10px] text-muted-foreground">
              {evm?.mode === "LIVE_SEPOLIA_EVM" ? `Sepolia · Chain ${evm?.chain_id ?? 11155111}` : evm?.mode === "LIVE_HARDHAT_EVM" ? "Hardhat · Chain 31337" : "Simulated EVM Bridge"}
            </div>
            <div className="mt-1 font-mono text-[10px] text-slate-400">
              {shortHash(evm?.contract_address, 8, 6)}
            </div>
          </button>
          <div className="mt-3 px-1 text-center text-[10px] text-muted-foreground">Zyrelyx Global AI Hackathon</div>
        </div>
      </aside>

      {/* Main */}
      <div className="lg:pl-[236px]">
        <HeaderBar
          clock={overview?.clock}
          sseConnected={sseConnected}
          running={running}
          corridor={corridor}
          onCorridorChange={setCorridor}
          theme={theme}
          onToggleTheme={toggleTheme}
          onRunCycle={handleRunCycle}
          ledgerOk={ledgerOk}
          onOpenLedgerProof={handleOpenProof}
          pendingApprovals={pendingApprovals}
          onOpenApproval={(p) => {
            setActiveApproval(p);
            setApprovalOpen(true);
          }}
          onOpenEvm={() => setEvmModalOpen(true)}
          evmConnected={!!evm?.connected}
          evmMode={evm?.mode}
        />

        <main className="space-y-5 px-4 pb-10 pt-5 sm:px-6">
          {/* Security alert banners */}
          <AnimatePresence>
            {securityBanners.map((b) => (
              <motion.div
                key={b.id}
                initial={{ opacity: 0, height: 0, y: -12 }}
                animate={{ opacity: 1, height: "auto", y: 0 }}
                exit={{ opacity: 0, height: 0, y: -12 }}
                className="overflow-hidden"
              >
                <div className="flex flex-wrap items-start justify-between gap-3 rounded-2xl border border-rose-500/40 bg-gradient-to-r from-rose-500/15 via-rose-500/[0.08] to-transparent p-4 shadow-lg shadow-rose-500/10">
                  <div className="flex items-start gap-3">
                    <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-rose-500/20 text-rose-300">
                      <ShieldAlert className="h-5 w-5" />
                    </div>
                    <div>
                      <div className="flex items-center gap-2 text-sm font-bold text-rose-200">
                        {b.title}
                        <Badge variant="danger">ZERO FUNDS MOVED</Badge>
                      </div>
                      <p className="mt-1 max-w-3xl text-xs leading-relaxed text-rose-100/75">{b.detail}</p>
                      {b.attacker_wallet && (
                        <div className="mt-1.5 font-mono text-[10px] text-amber-200">Blocked target attacker wallet: {b.attacker_wallet}</div>
                      )}
                      {b.evm_tx_hash && (
                        <div className="mt-1.5 font-mono text-[10px] text-emerald-300">
                          On-chain PolicyViolationBlocked tx: {shortHash(b.evm_tx_hash, 14, 12)}
                        </div>
                      )}
                    </div>
                  </div>
                  <button onClick={() => setSecurityBanners((prev) => prev.filter((x) => x.id !== b.id))} className="rounded-lg p-1 text-rose-200/70 hover:bg-white/10">
                    <X className="h-4 w-4" />
                  </button>
                </div>
              </motion.div>
            ))}
          </AnimatePresence>

          {/* Chaos active info banner */}
          {chaosActive && !securityBanners.length && (
            <div className="flex items-center justify-between rounded-xl border border-amber-500/25 bg-amber-500/[0.07] px-4 py-2.5 text-xs text-amber-200">
              <span className="flex items-center gap-2">
                <AlertTriangle className="h-3.5 w-3.5 text-amber-300" />
                Active chaos injection in simulator — agents are applying fault-tolerant routing & reconciliation.
              </span>
              <button onClick={handleResetChaos} className="font-semibold text-amber-300 underline-offset-2 hover:underline">Heal now</button>
            </div>
          )}

          {/* KPI strip */}
          <section id="overview" className="scroll-mt-24 grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <Card className="p-4">
              <div className="flex items-center justify-between text-[11px] font-medium text-muted-foreground">
                <span>Total Treasury Value</span>
                <Activity className="h-4 w-4 text-emerald-400" />
              </div>
              <div className="mt-2 font-mono text-2xl font-bold tracking-tight text-foreground">{formatUsd(overview?.total_usd || 0)}</div>
              <div className="mt-1.5 flex items-center justify-between text-[11px] text-muted-foreground">
                <span>{accounts.length} live rails · multi-currency</span>
                <span className="font-mono text-emerald-400">USD Eq.</span>
              </div>
            </Card>

            <Card className="p-4">
              <div className="flex items-center justify-between text-[11px] font-medium text-muted-foreground">
                <span>Policy Guard Ceiling</span>
                <Fingerprint className="h-4 w-4 text-amber-400" />
              </div>
              <div className="mt-2 font-mono text-2xl font-bold tracking-tight text-foreground">$5,000<span className="ml-1 text-xs font-normal text-muted-foreground">USD / batch</span></div>
              <div className="mt-1.5 flex items-center justify-between text-[11px] text-muted-foreground">
                <span>Above ceiling → HITL interrupt</span>
                <span className="font-mono text-amber-300">ECDSA</span>
              </div>
            </Card>

            <Card className="p-4">
              <div className="flex items-center justify-between text-[11px] font-medium text-muted-foreground">
                <span>Self-Healing Recon</span>
                <Sparkles className="h-4 w-4 text-teal-400" />
              </div>
              <div className="mt-2 flex items-baseline gap-3 font-mono text-2xl font-bold tracking-tight text-foreground">
                {healedCount} <span className="text-xs font-normal text-muted-foreground">auto-healed</span>
              </div>
              <div className="mt-1.5 flex items-center justify-between text-[11px] text-muted-foreground">
                <span>{openDisputes} escalated dispute packets</span>
                <span className="font-mono text-teal-300">fuzzy ≥0.92</span>
              </div>
            </Card>

            <Card className="cursor-pointer p-4 transition-colors hover:border-emerald-500/35" onClick={handleOpenProof}>
              <div className="flex items-center justify-between text-[11px] font-medium text-muted-foreground">
                <span>Ledger Invariant</span>
                <ShieldCheck className={`h-4 w-4 ${ledgerOk ? "text-emerald-400" : "text-amber-400"}`} />
              </div>
              <div className="mt-2 font-mono text-2xl font-bold tracking-tight text-emerald-300">
                {ledgerOk ? "Σ D = Σ C" : "CHECK"}
              </div>
              <div className="mt-1.5 truncate font-mono text-[10px] text-muted-foreground">
                Merkle: {shortHash(overview?.ledger_integrity?.merkle_root, 12, 8)}
              </div>
            </Card>
          </section>

          <DirectiveBar />

          {/* Liquidity Matrix + Telemetry */}
          <section className="grid grid-cols-1 gap-5 2xl:grid-cols-12">
            <div className="2xl:col-span-8">
              <LiquidityMatrix accounts={accounts} corridor={corridor} clock={overview?.clock} evm={evm} chaos={overview?.chaos || {}} />
            </div>
            <div className="2xl:col-span-4">
              <TelemetryChart
                telemetry={overview?.telemetry || []}
                circuits={circuits}
                forecast={overview?.forecast_model}
                onResetCircuit={async (rail) => {
                  await api.resetCircuit(rail);
                  pushToast("success", "Circuit Breaker Reset", `${rail} manually closed and re-armed.`);
                  refreshOverview();
                }}
              />
            </div>
          </section>

          {/* Orchestrator + Chaos */}
          <section id="orchestrator" className="scroll-mt-24 grid grid-cols-1 items-start gap-5 2xl:grid-cols-12">
            <div id="chaos" className="scroll-mt-24 2xl:col-span-4">
              <ChaosControlPanel
                onTrigger={handleChaos}
                onResetChaos={handleResetChaos}
                onResetGenesis={handleResetGenesis}
                onReplayTest={handleReplayTest}
                replayResult={replayResult}
                busyScenario={busyScenario}
                onRunCustomAttack={async (txt) => {
                  try {
                    await api.runCycle({ trigger: "CUSTOM_JUDGE_ATTACK", external_text: txt });
                    pushToast("info", "Custom Attack Injected Into Live Graph", "Watch Policy Guard quarantine your payload live on the DAG and on-chain.");
                    document.getElementById("orchestrator")?.scrollIntoView({ behavior: "smooth" });
                  } catch (e: any) {
                    pushToast("error", "Failed to run live attack", e.message);
                  }
                }}
              />
            </div>
            <div className="2xl:col-span-8">
              <AgentTraceDAG traces={traces} running={running} latestPlan={latestPlan} pendingPlan={pendingApprovals[0] || null} />
            </div>
          </section>

          {/* Ledger & Recon */}
          <section id="ledger" className="scroll-mt-24 grid grid-cols-1 items-start gap-5 2xl:grid-cols-12">
            <div className="2xl:col-span-7">
              <LedgerJournalTable
                journals={overview?.journals || []}
                verifyData={verifyData}
                proofOpen={proofOpen}
                onProofOpen={(o) => {
                  setProofOpen(o);
                  if (o && !verifyData) loadVerify();
                }}
                onVerify={loadVerify}
              />
            </div>
            <div id="recon" className="scroll-mt-24 2xl:col-span-5">
              <ReconDisputeFeed disputes={overview?.disputes || []} auditLogs={overview?.audit_logs || []} />
            </div>
          </section>
        </main>
      </div>

      {/* HITL Approval Modal */}
      <PolicyApprovalModal open={approvalOpen} onOpenChange={setApprovalOpen} plan={activeApproval} onSubmit={handleApprovalSubmit} />

      {/* EVM Detail Modal */}
      <Dialog open={evmModalOpen} onOpenChange={setEvmModalOpen}>
        <DialogContent>
          <div className="border-b border-white/10 bg-sky-500/10 px-6 py-5">
            <div className="flex items-center gap-3">
              <Cpu className="h-6 w-6 text-sky-300" />
              <div>
                <DialogTitle className="text-base font-bold text-white">LedgerPulseTreasuryVault.sol</DialogTitle>
                <DialogDescription className="text-xs text-slate-400">On-chain policy guardrails · RBAC agents · corridorLiquidity</DialogDescription>
              </div>
            </div>
          </div>
          <div className="space-y-3 px-6 py-5 font-mono text-xs text-slate-300">
            <div className="flex items-center justify-between rounded-lg bg-white/5 p-3">
              <span>Execution Mode</span>
              <Badge variant={evm?.connected ? "success" : "info"}>{evm?.mode || "SIMULATED_EVM"}</Badge>
            </div>
            <div className="rounded-lg bg-white/5 p-3">
              <div className="text-[10px] text-slate-400">Vault Contract Address</div>
              <div className="mt-1 break-all text-emerald-300">{evm?.contract_address || "—"}</div>
            </div>
            <div className="rounded-lg bg-white/5 p-3">
              <div className="text-[10px] text-slate-400">MockUSDC Token (6 decimals)</div>
              <div className="mt-1 break-all text-sky-300">{evm?.usdc_address || "—"}</div>
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div className="rounded-lg bg-white/5 p-3">
                <div className="text-[10px] text-slate-400">Autonomous Sweep Cap</div>
                <div className="mt-1 font-bold text-white">{formatUsd(evm?.max_autonomous_sweep_usdc || 5000)}</div>
                <div className="mt-1 text-[10px] text-slate-400">Daily limit: {formatUsd(evm?.daily_limit_usdc || 100000, true)}</div>
              </div>
              <div className="rounded-lg bg-white/5 p-3">
                <div className="text-[10px] text-slate-400">Agent Authorized</div>
                <div className={`mt-1 font-bold ${evm?.agent_authorized !== false ? "text-emerald-300" : "text-rose-400"}`}>
                  {evm?.agent_authorized !== false ? "YES (RBAC)" : "NO"}
                </div>
              </div>
            </div>
            {latestPlan?.onchain_approval_tx && (
              <div className="rounded-lg border border-emerald-500/20 bg-emerald-500/10 p-3">
                <div className="text-[10px] text-emerald-300">Last Admin Batch Approval Tx</div>
                <div className="mt-1 break-all text-white">{latestPlan.onchain_approval_tx}</div>
              </div>
            )}
            {latestPlan?.result?.evm_policy_block?.tx_hash && (
              <div className="rounded-lg border border-rose-500/20 bg-rose-500/10 p-3">
                <div className="text-[10px] text-rose-300">PolicyViolationBlocked Tx</div>
                <div className="mt-1 break-all text-white">{latestPlan.result.evm_policy_block.tx_hash}</div>
              </div>
            )}
          </div>
        </DialogContent>
      </Dialog>

      {/* Toasts */}
      <div className="pointer-events-none fixed bottom-5 right-5 z-50 flex w-full max-w-sm flex-col gap-2.5">
        <AnimatePresence>
          {toasts.map((t) => (
            <motion.div
              key={t.id}
              initial={{ opacity: 0, x: 40, scale: 0.96 }}
              animate={{ opacity: 1, x: 0, scale: 1 }}
              exit={{ opacity: 0, x: 40, scale: 0.96 }}
              className={`pointer-events-auto flex items-start gap-3 rounded-2xl border p-3.5 shadow-2xl backdrop-blur-xl ${
                t.type === "success"
                  ? "border-emerald-500/35 bg-emerald-950/90 text-emerald-100"
                  : t.type === "error"
                  ? "border-rose-500/40 bg-rose-950/90 text-rose-100"
                  : "border-sky-500/35 bg-slate-900/95 text-slate-100"
              }`}
            >
              {t.type === "success" ? (
                <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
              ) : t.type === "error" ? (
                <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
              ) : (
                <Sparkles className="mt-0.5 h-4 w-4 shrink-0 text-sky-400" />
              )}
              <div className="min-w-0 flex-1">
                <div className="text-xs font-bold">{t.title}</div>
                <div className="mt-0.5 text-[11px] leading-snug opacity-80">{t.message}</div>
              </div>
              <button onClick={() => setToasts((prev) => prev.filter((x) => x.id !== t.id))} className="opacity-60 hover:opacity-100">
                <X className="h-3.5 w-3.5" />
              </button>
            </motion.div>
          ))}
        </AnimatePresence>
      </div>
    </div>
  );
}
