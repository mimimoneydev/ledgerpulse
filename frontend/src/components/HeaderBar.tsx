"use client";

import { motion } from "framer-motion";
import {
  Activity,
  AlertTriangle,
  ChevronDown,
  Globe2,
  Loader2,
  Moon,
  Play,
  ShieldCheck,
  Sun,
  Zap,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import type { ClockInfo, Plan } from "@/lib/api";
import { formatUsd } from "@/lib/formatters";

interface Props {
  clock?: ClockInfo;
  sseConnected: boolean;
  running: boolean;
  corridor: string;
  onCorridorChange: (c: string) => void;
  theme: "dark" | "light";
  onToggleTheme: () => void;
  onRunCycle: () => void;
  ledgerOk: boolean;
  onOpenLedgerProof: () => void;
  pendingApprovals: Plan[];
  onOpenApproval: (plan: Plan) => void;
  onOpenEvm: () => void;
  evmConnected: boolean;
  evmMode?: string;
}

export function HeaderBar({
  clock,
  sseConnected,
  running,
  corridor,
  onCorridorChange,
  theme,
  onToggleTheme,
  onRunCycle,
  ledgerOk,
  onOpenLedgerProof,
  pendingApprovals,
  onOpenApproval,
  onOpenEvm,
  evmConnected,
  evmMode,
}: Props) {
  return (
    <header className="sticky top-0 z-30 border-b border-border/70 bg-background/80 backdrop-blur-xl">
      <div className="flex flex-wrap items-center justify-between gap-4 px-6 py-4">
        <div className="flex items-center gap-4">
          <div>
            <div className="flex items-center gap-2.5">
              <h1 className="text-lg font-bold tracking-tight text-foreground sm:text-xl">Treasury Command Center</h1>
              <span className="hidden rounded-md border border-emerald-500/25 bg-emerald-500/10 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-emerald-400 sm:inline">
                v1.0 LIVE
              </span>
            </div>
            <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
              <span className="inline-flex items-center gap-1.5">
                <Globe2 className="h-3.5 w-3.5 text-emerald-400" />
                EAC + Cross-Border USD/USDC
              </span>
              <span className="text-border">•</span>
              {clock && (
                <span
                  className={`inline-flex items-center gap-1.5 rounded-md px-1.5 py-0.5 font-mono text-[11px] ${
                    clock.weekend_freeze_active
                      ? "bg-rose-500/10 text-rose-300"
                      : clock.is_simulated
                      ? "bg-amber-500/15 text-amber-300"
                      : "text-muted-foreground"
                  }`}
                >
                  <Activity className="h-3 w-3" />
                  {clock.display}
                  {clock.is_simulated && <span className="font-bold text-amber-300">· SIM</span>}
                </span>
              )}
            </div>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {/* Corridor selector */}
          <div className="relative">
            <select
              value={corridor}
              onChange={(e) => onCorridorChange(e.target.value)}
              className="h-10 appearance-none rounded-xl border border-border bg-card pl-3 pr-8 text-xs font-medium text-foreground focus:outline-none focus:ring-2 focus:ring-emerald-500/40"
              aria-label="Active corridor"
            >
              <option value="ALL">All Corridors (Pan-African)</option>
              <option value="UG">Uganda · UGX Rails</option>
              <option value="KE">Kenya · KES Rails</option>
              <option value="NG">Nigeria · NGN Rails</option>
              <option value="XBOUND">Cross-Border · USDC Vault</option>
            </select>
            <ChevronDown className="pointer-events-none absolute right-2.5 top-3 h-4 w-4 text-muted-foreground" />
          </div>

          {/* Ledger Integrity */}
          <button
            onClick={onOpenLedgerProof}
            className="inline-flex h-10 items-center gap-2 rounded-xl border border-border bg-card px-3 text-xs font-medium transition-colors hover:border-emerald-500/40"
          >
            <ShieldCheck className={`h-4 w-4 ${ledgerOk ? "text-emerald-400" : "text-amber-400"}`} />
            <span className="hidden xl:inline">Ledger {ledgerOk ? "Verified" : "Check"}</span>
          </button>

          {/* EVM status pill */}
          <button
            onClick={onOpenEvm}
            className="hidden h-10 items-center gap-2 rounded-xl border border-border bg-card px-2.5 text-xs font-medium transition-colors hover:border-sky-500/40 xl:inline-flex"
          >
            <span className={`h-2 w-2 rounded-full ${evmConnected ? "bg-emerald-400 shadow-[0_0_8px_#34d399]" : "bg-sky-400"}`} />
            <span className="hidden 2xl:inline">{evmConnected ? (evmMode === "LIVE_SEPOLIA_EVM" ? "Sepolia EVM Live" : "Hardhat EVM Live") : "Simulated EVM"}</span>
            <span className="2xl:hidden">EVM</span>
          </button>

          {/* Theme toggle */}
          <Button variant="outline" size="icon" onClick={onToggleTheme} aria-label="Toggle theme" className="h-10 w-10 rounded-xl">
            {theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
          </Button>

          {/* SSE live indicator */}
          <div className="hidden h-10 items-center gap-1.5 rounded-xl border border-border bg-card px-2.5 text-[11px] font-semibold 2xl:flex">
            <span className={`relative flex h-2 w-2 ${sseConnected ? "" : "opacity-60"}`}>
              {sseConnected && <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-emerald-400 opacity-75" />}
              <span className={`relative inline-flex h-2 w-2 rounded-full ${sseConnected ? "bg-emerald-400" : "bg-amber-400"}`} />
            </span>
            <span className="font-mono">{sseConnected ? "SSE LIVE" : "SYNCING"}</span>
          </div>

          {/* Pending approval button */}
          {pendingApprovals.length > 0 && (
            <motion.div initial={{ scale: 0.95, opacity: 0 }} animate={{ scale: 1, opacity: 1 }}>
              <Button
                variant="outline"
                onClick={() => onOpenApproval(pendingApprovals[0])}
                className="h-10 border-amber-500/50 bg-amber-500/15 text-amber-300 hover:bg-amber-500/25"
              >
                <AlertTriangle className="mr-2 h-4 w-4 animate-pulse" />
                Approve {formatUsd(pendingApprovals[0].total_usd, true)}
              </Button>
            </motion.div>
          )}

          {/* Main CTA */}
          <Button
            onClick={onRunCycle}
            disabled={running}
            size="lg"
            className="relative h-10 overflow-hidden rounded-xl bg-gradient-to-r from-emerald-500 to-teal-400 px-5 font-semibold text-slate-950 shadow-lg shadow-emerald-500/25 hover:from-emerald-400 hover:to-teal-300"
          >
            <span className="absolute inset-y-0 w-1/3 animate-shimmer-sweep bg-gradient-to-r from-transparent via-white/35 to-transparent" />
            {running ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <Play className="mr-2 h-4 w-4 fill-current" />}
            {running ? "Agents Running…" : "Run Autonomous Cycle"}
          </Button>
        </div>
      </div>
    </header>
  );
}
