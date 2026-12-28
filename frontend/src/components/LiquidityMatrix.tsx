"use client";

import { motion } from "framer-motion";
import { Clock, Flame, Landmark, Layers, Link2, ShieldAlert, Timer, ZapOff } from "lucide-react";
import { Card } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import type { Account, ClockInfo } from "@/lib/api";
import { formatCurrency, formatUsd } from "@/lib/formatters";

interface Props {
  accounts: Account[];
  corridor: string;
  clock?: ClockInfo;
  evm: Record<string, any>;
  chaos: Record<string, any>;
}

function BrandLogo({ rail }: { rail: string }) {
  if (rail === "MTN_MOMO")
    return <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-[#ffcb05] px-1 text-[10px] font-black tracking-tighter text-black shadow-md shadow-yellow-500/10">MTN</div>;
  if (rail === "AIRTEL_MONEY")
    return <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-[#e40000] text-[11px] font-bold italic tracking-tight text-white shadow-md shadow-red-500/15">airtel</div>;
  if (rail === "MPESA_DARAJA")
    return <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-[#43a047] px-0.5 text-[8px] font-black tracking-tighter whitespace-nowrap text-white shadow-md shadow-green-500/15">M-PESA</div>;
  if (rail === "STANBIC_RTGS")
    return <div className="flex h-11 w-12 flex-col items-center justify-center rounded-xl bg-[#0076be] text-white shadow-md shadow-sky-600/15"><Landmark className="h-3.5 w-3.5 shrink-0" /><span className="mt-0.5 whitespace-nowrap text-[6px] font-bold leading-none tracking-tight">STANBIC</span></div>;
  if (rail === "EVM_VAULT")
    return (
      <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-gradient-to-br from-[#2775ca] to-[#38bdf8] text-white shadow-md shadow-sky-500/20">
        <span className="text-xl font-black">$</span>
      </div>
    );
  return <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-gradient-to-br from-orange-500 to-amber-400 text-sm font-black text-white">₦</div>;
}

export function LiquidityMatrix({ accounts, corridor, clock, evm, chaos }: Props) {
  const filtered = corridor === "ALL" ? accounts : accounts.filter((a) => a.corridor === corridor);

  return (
    <Card className="p-5">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
            <Layers className="h-4 w-4 text-emerald-400" />
            Multi-Corridor Liquidity Matrix
          </h2>
          <p className="mt-0.5 text-xs text-muted-foreground">Live float positions across telco wallets, bank RTGS and on-chain USDC vault</p>
        </div>
        <div className="flex items-center gap-2 text-[11px] text-muted-foreground">
          <span className="inline-flex items-center gap-1.5"><span className="h-2 w-2 rounded-full bg-emerald-400" /> Rail Nominal</span>
          <span className="inline-flex items-center gap-1.5"><span className="h-2 w-2 rounded-full bg-amber-400" /> Chaos / Cutoff</span>
          <span className="inline-flex items-center gap-1.5"><span className="h-2 w-2 rounded-full bg-rose-400" /> Breaker Open</span>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3">
        {filtered.map((a, idx) => {
          const ratio = a.initial_balance > 0 ? (a.balance / a.initial_balance) * 100 : 100;
          const pctDelta = a.initial_balance > 0 ? ratio - 100 : 0;
          const cbOpen = a.circuit_state === "OPEN";
          const cbHalf = a.circuit_state === "HALF_OPEN";
          const isBankFrozen = a.rail === "STANBIC_RTGS" && clock?.weekend_freeze_active;
          const isBankCutoffSoon = a.rail === "STANBIC_RTGS" && !isBankFrozen && clock?.cutoff_imminent;
          const mtnChaos = a.rail === "MTN_MOMO" && (chaos?.telco_timeout_rails || []).includes("MTN_MOMO");

          return (
            <motion.div
              key={a.id}
              layout
              initial={{ opacity: 0, y: 14 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ delay: idx * 0.04, duration: 0.35 }}
              className={`group relative overflow-hidden rounded-2xl border p-4 transition-all ${
                cbOpen || mtnChaos
                  ? "border-rose-500/35 bg-gradient-to-b from-rose-500/[0.06] to-card"
                  : isBankFrozen || isBankCutoffSoon
                  ? "border-amber-500/30 bg-gradient-to-b from-amber-500/[0.05] to-card"
                  : "border-border/80 bg-background/40 hover:border-emerald-500/35 hover:shadow-lg hover:shadow-emerald-500/[0.06]"
              }`}
            >
              {/* Subtle corner glow */}
              <div className="pointer-events-none absolute -right-10 -top-10 h-28 w-28 rounded-full bg-emerald-500/[0.04] blur-2xl transition-opacity group-hover:opacity-100" />

              <div className="flex items-start justify-between gap-2">
                <div className="flex items-center gap-3">
                  <BrandLogo rail={a.rail} />
                  <div>
                    <div className="text-[13px] font-semibold leading-tight text-foreground">{a.name}</div>
                    <div className="mt-1 flex items-center gap-1.5 text-[10px] text-muted-foreground">
                      <span className="rounded bg-muted px-1.5 py-0.5 font-mono font-semibold text-foreground/80">{a.currency}</span>
                      <span>{a.country}</span>
                    </div>
                  </div>
                </div>

                {cbOpen ? (
                  <Badge variant="danger" className="shrink-0"><ZapOff className="h-3 w-3" /> OPEN</Badge>
                ) : cbHalf ? (
                  <Badge variant="warning" className="shrink-0">HALF-OPEN</Badge>
                ) : (
                  <Badge variant="success" className="shrink-0 normal-case">
                    <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" /> CLOSED
                  </Badge>
                )}
              </div>

              {/* Balance */}
              <div className="mt-4">
                <motion.div
                  key={`${a.id}-${Math.round(a.balance)}`}
                  initial={{ opacity: 0.5, y: 3 }}
                  animate={{ opacity: 1, y: 0 }}
                  className="font-mono text-[21px] font-bold leading-tight tracking-tight text-foreground"
                >
                  {a.currency === "USDC" ? (
                    <span>{a.balance.toLocaleString("en-US", { minimumFractionDigits: 2 })} <span className="text-sm font-semibold text-sky-400">USDC</span></span>
                  ) : (
                    formatCurrency(a.balance, a.currency)
                  )}
                </motion.div>
                <div className="mt-1.5 flex items-center justify-between text-xs">
                  <span className="font-mono text-muted-foreground">≈ {formatUsd(a.balance_usd)}</span>
                  <span className={`font-mono text-[11px] font-semibold ${pctDelta >= 0 ? "text-emerald-400" : "text-amber-300"}`}>
                    {pctDelta >= 0 ? "+" : ""}{pctDelta.toFixed(1)}% float
                  </span>
                </div>
              </div>

              {/* Float ratio bar */}
              <div className="mt-3 h-1.5 w-full overflow-hidden rounded-full bg-muted/80">
                <motion.div
                  className={`h-full rounded-full ${
                    isBankFrozen ? "bg-gradient-to-r from-amber-500 to-orange-400" : cbOpen ? "bg-gradient-to-r from-rose-500 to-orange-400" : "bg-gradient-to-r from-emerald-500 to-teal-300"
                  }`}
                  initial={{ width: 0 }}
                  animate={{ width: `${Math.max(3, Math.min(100, ratio))}%` }}
                  transition={{ duration: 0.7, ease: "easeOut" }}
                />
              </div>

              {/* Metadata pills */}
              <div className="mt-3.5 flex flex-wrap items-center gap-1.5 text-[10px] text-muted-foreground">
                <span className="inline-flex items-center gap-1 rounded-md border border-border/70 bg-muted/40 px-1.5 py-0.5">
                  <Layers className="h-2.5 w-2.5" /> Cap {formatCurrency(a.single_tranche_cap, a.currency, true)}
                </span>
                <span className="inline-flex items-center gap-1 rounded-md border border-border/70 bg-muted/40 px-1.5 py-0.5">
                  <Timer className="h-2.5 w-2.5" /> SLA {a.settlement_sla_minutes}m
                </span>
                <span className="rounded-md border border-border/70 bg-muted/40 px-1.5 py-0.5 font-mono">fee {a.fee_bps} bps</span>
              </div>

              {/* Contextual alert strips */}
              {isBankFrozen && (
                <div className="mt-3 flex items-center gap-1.5 rounded-lg border border-amber-500/30 bg-amber-500/10 px-2.5 py-1.5 text-[10px] font-medium text-amber-300">
                  <Clock className="h-3 w-3 shrink-0" />
                  <span>RTGS weekend freeze active — Mon 06:00 EAT value date</span>
                </div>
              )}
              {isBankCutoffSoon && (
                <div className="mt-3 flex items-center gap-1.5 rounded-lg border border-amber-500/30 bg-amber-500/10 px-2.5 py-1.5 text-[10px] font-medium text-amber-300">
                  <Flame className="h-3 w-3 shrink-0" />
                  <span>17:00 EAT cutoff imminent — Routing avoids new RTGS legs</span>
                </div>
              )}
              {mtnChaos && (
                <div className="mt-3 flex items-center gap-1.5 rounded-lg border border-rose-500/30 bg-rose-500/10 px-2.5 py-1.5 text-[10px] font-medium text-rose-300">
                  <ShieldAlert className="h-3 w-3 shrink-0" />
                  <span>Telco timeout chaos active — AMBIGUOUS_TIMEOUT monitoring</span>
                </div>
              )}
              {a.rail === "EVM_VAULT" && (
                <div className="mt-3 flex items-center justify-between rounded-lg border border-sky-500/20 bg-sky-500/[0.07] px-2.5 py-1.5 text-[10px] text-sky-300">
                  <span className="inline-flex items-center gap-1 font-medium">
                    <Link2 className="h-3 w-3" /> {evm?.connected ? "Live Hardhat Node" : "Deterministic EVM Sim"}
                  </span>
                  <span className="font-mono text-sky-200/80">Max 5k USDC/sweep</span>
                </div>
              )}
            </motion.div>
          );
        })}
      </div>
    </Card>
  );
}
