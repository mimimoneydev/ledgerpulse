"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  ArrowRight,
  Bot,
  CheckCircle2,
  Cpu,
  GitCompare,
  Loader2,
  Network,
  Radio,
  Route,
  ShieldCheck,
  TrendingUp,
  UserCheck,
} from "lucide-react";
import { Card } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import type { Plan, TraceEvent } from "@/lib/api";
import { formatTime, formatUsd, shortHash } from "@/lib/formatters";

interface Props {
  traces: TraceEvent[];
  running: boolean;
  latestPlan: Plan | null;
  pendingPlan: Plan | null;
}

const NODES = [
  { key: "supervisor_node", label: "Supervisor", sub: "LLM Tool-Calling", icon: Bot },
  { key: "forecast_node", label: "Forecast", sub: "Burn & Cutoff", icon: TrendingUp },
  { key: "routing_node", label: "Routing", sub: "FX / Tranches", icon: Route },
  { key: "policy_guard_node", label: "Policy Guard", sub: "Zero-Trust", icon: ShieldCheck },
  { key: "execution_node", label: "Execution", sub: "Idempotent", icon: Cpu },
  { key: "reconciliation_node", label: "Recon", sub: "Fuzzy USSD", icon: GitCompare },
];

const AGENT_COLORS: Record<string, string> = {
  FORECAST_AGENT: "bg-sky-500/15 text-sky-300 border-sky-500/25",
  ROUTING_AGENT: "bg-violet-500/15 text-violet-300 border-violet-500/25",
  POLICY_GUARD: "bg-amber-500/15 text-amber-300 border-amber-500/25",
  EXECUTION_NODE: "bg-emerald-500/15 text-emerald-300 border-emerald-500/25",
  RECON_AGENT: "bg-teal-500/15 text-teal-300 border-teal-500/25",
  HUMAN_CONTROLLER: "bg-yellow-500/15 text-yellow-200 border-yellow-500/30",
  LLM_SUPERVISOR: "bg-fuchsia-500/15 text-fuchsia-200 border-fuchsia-500/30",
};

export function AgentTraceDAG({ traces, running, latestPlan, pendingPlan }: Props) {
  const [filter, setFilter] = useState<"ALL" | "GUARD" | "TOOL">("ALL");
  const [showMatrix, setShowMatrix] = useState(true);
  const scrollRef = useRef<HTMLDivElement>(null);
  const autoScroll = useRef(true);

  useEffect(() => {
    if (autoScroll.current && scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [traces.length]);

  const planStatus = latestPlan?.status || pendingPlan?.status || "";
  const awaiting = planStatus === "AWAITING_HUMAN_APPROVAL" || (!!pendingPlan && !running);
  const blocked = planStatus === "BLOCKED_BY_POLICY";

  const nodeStates = useMemo(() => {
    return NODES.map((n) => {
      const evs = traces.filter((t) => t.node === n.key);
      if (evs.length === 0) return { ...n, state: "idle", latency: null as number | null, detail: "Standby" };
      const last = evs[evs.length - 1];
      const lat = [...evs].reverse().find((e) => e.latency_ms > 0)?.latency_ms ?? last.latency_ms;
      if (last.phase === "guardrail") {
        const tl = last.title.toLowerCase();
        if (tl.includes("blocked")) return { ...n, state: "blocked", latency: lat, detail: "Blocked" };
        if (tl.includes("sign-off") || tl.includes("cleared")) return { ...n, state: "done", latency: lat, detail: "Signed Off" };
        return { ...n, state: "warning", latency: lat, detail: "HITL Paused" };
      }
      if (last.phase === "complete" || (n.key === "policy_guard_node" && last.phase === "complete")) {
        return { ...n, state: "done", latency: lat, detail: "Verified" };
      }
      if (running) {
        return { ...n, state: "active", latency: lat, detail: "Reasoning…" };
      }
      // Cycle ended early (e.g. paused at HITL): mark completed node as done
      return { ...n, state: "done", latency: lat, detail: "Complete" };
    });
  }, [traces, running]);

  const filteredTraces = traces.filter((t) => {
    if (filter === "ALL") return true;
    if (filter === "GUARD") return t.phase === "guardrail" || t.agent === "POLICY_GUARD" || t.agent === "HUMAN_CONTROLLER";
    return t.phase === "tool" || t.phase === "complete";
  });

  const matrix = (latestPlan?.comparison || []).slice(0, 10);

  return (
    <Card className="flex flex-col overflow-hidden">
      {/* DAG Header */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/70 px-5 py-4">
        <div>
          <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
            <Network className="h-4 w-4 text-emerald-400" />
            LangGraph Live Orchestration DAG
          </h2>
          <p className="mt-0.5 text-xs text-muted-foreground">Cyclic multi-agent graph · checkpointed state · deterministic guardrails</p>
        </div>
        <div className="flex items-center gap-2">
          {latestPlan && (
            <span className="font-mono text-[10px] text-muted-foreground">{latestPlan.plan_id}</span>
          )}
          {traces.filter((t) => t.node === "supervisor_node" && t.phase === "tool").length > 0 && (
            <span className="inline-flex items-center rounded-full border border-fuchsia-500/35 bg-fuchsia-500/10 px-2 py-0.5 font-mono text-[9px] font-semibold text-fuchsia-200">
              <Bot className="mr-1 h-2.5 w-2.5" /> {traces.filter((t) => t.node === "supervisor_node" && t.phase === "tool").length} TOOL CALLS
            </span>
          )}
          {traces.some((t) => t.phase === "loop") && (
            <span className="inline-flex items-center rounded-full border border-sky-500/30 bg-sky-500/10 px-2 py-0.5 font-mono text-[9px] font-semibold text-sky-300">
              ↻ CYCLIC LOOP ×{traces.filter((t) => t.phase === "loop").length}
            </span>
          )}
          <Badge variant={running ? "info" : blocked ? "danger" : awaiting ? "warning" : "success"}>
            {running ? <><Loader2 className="h-2.5 w-2.5 animate-spin" /> RUNNING</> : blocked ? "BLOCKED" : awaiting ? "HITL PAUSED" : latestPlan ? latestPlan.status : "IDLE"}
          </Badge>
        </div>
      </div>

      {/* Visual multi-agent DAG (Supervisor → 5-node LangGraph) */}
      <div className="bg-subtle-grid px-5 pb-4 pt-5">
        <div className="grid grid-cols-3 items-stretch gap-1.5 sm:grid-cols-6 sm:gap-2.5">
          {nodeStates.map((n, i) => {
            const Icon = n.icon;
            const isActive = n.state === "active";
            const isDone = n.state === "done";
            const isWarn = n.state === "warning";
            const isBlock = n.state === "blocked";
            return (
              <div key={n.key} className="relative flex items-center">
                <motion.div
                  animate={isActive ? { scale: [1, 1.03, 1] } : { scale: 1 }}
                  transition={isActive ? { repeat: Infinity, duration: 1.4 } : { duration: 0.2 }}
                  className={`relative w-full rounded-xl border p-2.5 text-center transition-all sm:p-3 ${
                    isActive
                      ? "border-emerald-400 bg-emerald-500/15 shadow-[0_0_24px_rgba(16,185,129,0.28)]"
                      : isBlock
                      ? "border-rose-500/60 bg-rose-500/15 shadow-[0_0_20px_rgba(244,63,94,0.2)]"
                      : isWarn
                      ? "border-amber-400/60 bg-amber-500/15 shadow-[0_0_20px_rgba(245,158,11,0.18)]"
                      : isDone
                      ? "border-emerald-500/35 bg-emerald-500/[0.07]"
                      : "border-border bg-card/70"
                  }`}
                >
                  {isActive && <span className="absolute -inset-1 animate-pulse rounded-xl border border-emerald-500/25" />}
                  <div className="mx-auto flex h-8 w-8 items-center justify-center rounded-lg bg-muted/60 sm:h-9 sm:w-9">
                    {isActive ? (
                      <Loader2 className="h-4 w-4 animate-spin text-emerald-300" />
                    ) : isDone ? (
                      <CheckCircle2 className="h-4 w-4 text-emerald-400" />
                    ) : isWarn ? (
                      <UserCheck className="h-4 w-4 text-amber-300" />
                    ) : isBlock ? (
                      <ShieldCheck className="h-4 w-4 text-rose-400" />
                    ) : (
                      <Icon className="h-4 w-4 text-muted-foreground" />
                    )}
                  </div>
                  <div className="mt-2 text-[11px] font-semibold text-foreground sm:text-xs">{n.label}</div>
                  <div className="hidden text-[9px] text-muted-foreground sm:block">{n.sub}</div>
                  <div className="mt-1.5 font-mono text-[9px] text-muted-foreground sm:text-[10px]">
                    {n.latency != null ? `${Math.round(n.latency)}ms` : n.detail}
                  </div>
                </motion.div>

                {i < NODES.length - 1 && (
                  <div className="pointer-events-none absolute -right-1.5 top-1/2 z-10 hidden -translate-y-1/2 sm:block sm:-right-3">
                    <svg width="20" height="12" viewBox="0 0 20 12" className="overflow-visible">
                      <line
                        x1="0" y1="6" x2="14" y2="6"
                        stroke={isDone ? "#10b981" : "#475569"}
                        strokeWidth="1.8"
                        strokeDasharray={isActive ? "4 3" : undefined}
                        className={isActive ? "animate-dash-flow" : ""}
                      />
                      <path d="M12 2 L18 6 L12 10" fill="none" stroke={isDone ? "#10b981" : "#64748b"} strokeWidth="1.8" />
                    </svg>
                  </div>
                )}
              </div>
            );
          })}
        </div>

        {/* Policy Guard branch strip */}
        <div className="mt-3 grid grid-cols-3 gap-2 text-[10px]">
          <div className={`rounded-lg border px-2.5 py-1.5 text-center font-medium transition-all ${!blocked && !awaiting && (latestPlan || running) ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300" : "border-border/50 bg-background/30 text-muted-foreground"}`}>
            ≤ $5k → Autonomous Execution
          </div>
          <div className={`rounded-lg border px-2.5 py-1.5 text-center font-medium transition-all ${awaiting ? "border-amber-500/60 bg-amber-500/15 text-amber-200 shadow-[0_0_16px_rgba(245,158,11,0.2)]" : "border-border/50 bg-background/30 text-muted-foreground"}`}>
            &gt; $5k → HITL Interrupt + ECDSA On-Chain Verify
          </div>
          <div className={`rounded-lg border px-2.5 py-1.5 text-center font-medium transition-all ${blocked ? "border-rose-500/60 bg-rose-500/15 text-rose-200 shadow-[0_0_16px_rgba(244,63,94,0.22)]" : "border-border/50 bg-background/30 text-muted-foreground"}`}>
            Injection → PolicyViolationBlocked (EVM)
          </div>
        </div>
      </div>

      {/* Trace terminal */}
      <div className="border-t border-border/70 px-5 pt-3">
        <div className="flex items-center justify-between pb-2.5">
          <div className="flex items-center gap-2 text-[11px] font-semibold text-foreground">
            <Radio className={`h-3.5 w-3.5 ${running ? "animate-pulse text-emerald-400" : "text-muted-foreground"}`} />
            Agent Reasoning Stream
            <span className="rounded bg-muted px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">{traces.length}</span>
          </div>
          <div className="flex gap-1">
            {[
              { id: "ALL", label: "All" },
              { id: "GUARD", label: "Guardrails" },
              { id: "TOOL", label: "Tools" },
            ].map((f) => (
              <button
                key={f.id}
                onClick={() => setFilter(f.id as any)}
                className={`rounded-md px-2 py-1 text-[10px] font-medium transition-colors ${filter === f.id ? "bg-emerald-500/15 text-emerald-300" : "text-muted-foreground hover:bg-muted/60"}`}
              >
                {f.label}
              </button>
            ))}
          </div>
        </div>

        <div
          ref={scrollRef}
          onScroll={() => {
            const el = scrollRef.current;
            if (!el) return;
            autoScroll.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
          }}
          className="h-[290px] space-y-2 overflow-y-auto rounded-xl border border-border/60 bg-[#060b14] p-3 dark:bg-[#060b14]"
        >
          {filteredTraces.length === 0 ? (
            <div className="flex h-full flex-col items-center justify-center text-center text-xs text-slate-500">
              <Network className="mb-2 h-8 w-8 text-emerald-500/40" />
              <p className="font-medium text-slate-300">Ready for autonomous orchestration</p>
              <p className="mt-1 max-w-xs text-[11px] text-slate-500">Click “Run Autonomous Cycle” above or fire a chaos trigger to watch deterministic multi-agent reasoning stream live over SSE.</p>
            </div>
          ) : (
            <AnimatePresence initial={false}>
              {filteredTraces.map((t, idx) => {
                const isGuard = t.phase === "guardrail";
                const isBlockedEv = t.title.toLowerCase().includes("blocked");
                return (
                  <motion.div
                    key={`${t.cycle_id || ""}-${t.seq ?? idx}-${idx}`}
                    initial={{ opacity: 0, x: -8 }}
                    animate={{ opacity: 1, x: 0 }}
                    transition={{ duration: 0.2 }}
                    className={`rounded-lg border p-2.5 ${
                      t.phase === "loop"
                        ? "border-sky-500/40 bg-sky-500/[0.08]"
                        : t.agent === "LLM_SUPERVISOR"
                        ? "border-fuchsia-500/30 bg-fuchsia-500/[0.06]"
                        : isGuard
                        ? isBlockedEv
                          ? "border-rose-500/35 bg-rose-500/[0.09]"
                          : "border-amber-500/30 bg-amber-500/[0.07]"
                        : "border-white/[0.05] bg-white/[0.02]"
                    }`}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <span className={`rounded border px-1.5 py-0.5 font-mono text-[9px] font-bold ${AGENT_COLORS[t.agent] || "bg-slate-500/15 text-slate-300 border-slate-500/25"}`}>
                          {t.agent}
                        </span>
                        <span className="text-[10px] font-medium text-slate-300">{t.phase.toUpperCase()}</span>
                      </div>
                      <div className="flex items-center gap-2 font-mono text-[10px] text-slate-500">
                        {t.latency_ms > 0 && <span className="rounded bg-slate-800/80 px-1.5 py-0.5 text-emerald-300/90">{Math.round(t.latency_ms)}ms</span>}
                        <span>#{t.seq ?? idx + 1}</span>
                      </div>
                    </div>
                    <div className="mt-1.5 text-xs font-semibold text-slate-100">{t.title}</div>
                    <p className="mt-0.5 text-[11px] leading-relaxed text-slate-400">{t.detail}</p>
                  </motion.div>
                );
              })}
            </AnimatePresence>
          )}
        </div>
      </div>

      {/* Route Cost & FX Optimizer Matrix */}
      {latestPlan && (
        <div className="px-5 pb-5 pt-4">
          <button
            onClick={() => setShowMatrix((v) => !v)}
            className="flex w-full items-center justify-between rounded-lg py-1 text-left text-xs font-semibold text-foreground hover:text-emerald-300"
          >
            <span className="flex items-center gap-2">
              <ArrowRight className="h-3.5 w-3.5 text-emerald-400" />
              Multi-Rail Cost & Route Optimizer ({matrix.length} candidates)
            </span>
            <span className="text-[10px] font-normal text-muted-foreground">{showMatrix ? "Hide" : "Show"}</span>
          </button>

          {showMatrix && (
            <div className="mt-2 space-y-2">
              {latestPlan.routes.length > 0 && (
                <div className="grid gap-2 sm:grid-cols-2">
                  {latestPlan.routes.map((r) => (
                    <div key={r.step_id} className="rounded-xl border border-emerald-500/25 bg-emerald-500/[0.05] p-2.5">
                      <div className="flex items-center justify-between text-[11px] font-semibold text-foreground">
                        <span className="font-mono text-[10px]">{r.from_account_id} → {r.to_account_id}</span>
                        <span className="text-emerald-300">{formatUsd(r.amount_usd)}</span>
                      </div>
                      <div className="mt-1 flex flex-wrap gap-1.5 text-[10px] text-muted-foreground">
                        <span className="rounded bg-muted/70 px-1.5 py-0.5">{r.tranche_count} tranche{r.tranche_count > 1 ? "s" : ""}</span>
                        <span className="rounded bg-muted/70 px-1.5 py-0.5 font-mono">cost ${r.effective_cost_usd.toFixed(2)}</span>
                        <span className="rounded bg-muted/70 px-1.5 py-0.5 font-mono">ETA {r.eta_minutes}m</span>
                        {r.is_onchain && <span className="rounded bg-sky-500/15 px-1.5 py-0.5 text-sky-300">EVM VAULT</span>}
                      </div>
                    </div>
                  ))}
                </div>
              )}

              {matrix.length > 0 && (
                <div className="max-h-40 overflow-y-auto rounded-xl border border-border/60">
                  <table className="w-full text-left text-[10px]">
                    <thead className="sticky top-0 bg-card text-muted-foreground">
                      <tr className="border-b border-border">
                        <th className="px-2.5 py-1.5 font-medium">Candidate Pair</th>
                        <th className="px-2 py-1.5 font-medium">Total Cost</th>
                        <th className="px-2 py-1.5 font-medium">ETA</th>
                        <th className="px-2 py-1.5 font-medium">Score</th>
                        <th className="px-2.5 py-1.5 font-medium">Decision</th>
                      </tr>
                    </thead>
                    <tbody>
                      {matrix.map((m, i) => (
                        <tr key={i} className={`border-b border-border/40 ${m.eligible ? "" : "opacity-55"}`}>
                          <td className="px-2.5 py-1.5 font-medium text-foreground">{m.candidate_label}</td>
                          <td className="px-2 py-1.5 font-mono text-emerald-300">${m.total_cost_usd.toFixed(2)}</td>
                          <td className="px-2 py-1.5 font-mono">{m.eta_minutes}m</td>
                          <td className="px-2 py-1.5 font-mono">{m.composite_score.toFixed(1)}</td>
                          <td className="px-2.5 py-1.5">
                            {m.eligible ? (
                              <span className="text-emerald-400">Eligible</span>
                            ) : (
                              <span className="text-rose-400/90" title={m.rejection_reason || ""}>✕ {m.rejection_reason?.slice(0, 24)}</span>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </Card>
  );
}
