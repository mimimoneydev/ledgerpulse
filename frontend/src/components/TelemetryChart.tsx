"use client";

import { useState } from "react";
import { Activity, LineChart as LineIcon, RotateCcw, Shield } from "lucide-react";
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Card } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import type { CircuitBreaker } from "@/lib/api";

interface Props {
  telemetry: Record<string, number | string>[];
  circuits: CircuitBreaker[];
  onResetCircuit: (rail: string) => void;
  forecast?: any;
}

const SERIES = [
  { key: "STANBIC_UG", label: "Stanbic RTGS", color: "#38bdf8" },
  { key: "MTN_UG", label: "MTN MoMo", color: "#facc15" },
  { key: "USDC_VAULT", label: "USDC Vault", color: "#818cf8" },
  { key: "MPESA_KE", label: "M-Pesa KE", color: "#10b981" },
];

export function TelemetryChart({ telemetry, circuits, onResetCircuit, forecast }: Props) {
  const [mode, setMode] = useState<"LIVE" | "FORECAST">("LIVE");
  const ordered = telemetry.slice(-40);
  const displayCircuits = circuits.filter((c) =>
    ["MTN_MOMO", "AIRTEL_MONEY", "MPESA_DARAJA", "STANBIC_RTGS", "EVM_VAULT"].includes(c.rail)
  );

  return (
    <Card className="flex flex-col p-5">
      <div className="mb-3 flex items-center justify-between">
        <div>
          <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
            <Activity className="h-4 w-4 text-sky-400" />
            Liquidity Telemetry
          </h2>
          <p className="mt-0.5 text-xs text-muted-foreground">USD-equivalent corridor float · EAT</p>
        </div>
        <div className="flex rounded-lg border border-border bg-muted/40 p-0.5 text-[10px]">
            <button onClick={() => setMode("LIVE")} className={`rounded px-2 py-1 font-semibold ${mode === "LIVE" ? "bg-card text-foreground shadow" : "text-muted-foreground"}`}>Live</button>
            <button onClick={() => setMode("FORECAST")} className={`rounded px-2 py-1 font-semibold ${mode === "FORECAST" ? "bg-card text-sky-300 shadow" : "text-muted-foreground"}`}>Forecast +12h</button>
          </div>
      </div>

      <div className="flex flex-wrap gap-2.5 pb-2 text-[10px] text-muted-foreground">
        {SERIES.map((s) => (
          <span key={s.key} className="inline-flex items-center gap-1.5">
            <span className="h-2 w-2 rounded-full" style={{ backgroundColor: s.color }} />
            {s.label}
          </span>
        ))}
      </div>

      <div className="h-[190px] w-full">
        {mode === "LIVE" ? (
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={ordered} margin={{ top: 8, right: 4, left: -14, bottom: 0 }}>
              <defs>
                {SERIES.map((s) => (
                  <linearGradient key={s.key} id={`grad-${s.key}`} x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor={s.color} stopOpacity={0.28} />
                    <stop offset="95%" stopColor={s.color} stopOpacity={0.01} />
                  </linearGradient>
                ))}
              </defs>
              <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.09)" vertical={false} />
              <XAxis dataKey="label" tick={{ fontSize: 9, fill: "#94a3b8" }} tickLine={false} axisLine={false} minTickGap={28} />
              <YAxis tick={{ fontSize: 9, fill: "#94a3b8" }} tickLine={false} axisLine={false} tickFormatter={(v) => `$${Math.round(Number(v) / 1000)}k`} domain={["dataMin - 4000", "dataMax + 4000"]} />
              <Tooltip contentStyle={{ backgroundColor: "rgba(11, 18, 32, 0.95)", border: "1px solid rgba(148,163,184,0.2)", borderRadius: 12, fontSize: 11, color: "#f1f5f9" }} formatter={(value: any, name: any) => { const s = SERIES.find((x) => x.key === name); return [`$${Number(value).toLocaleString()}`, s?.label || name]; }} />
              {SERIES.map((s) => (<Area key={s.key} type="monotone" dataKey={s.key} stroke={s.color} strokeWidth={1.8} fill={`url(#grad-${s.key})`} isAnimationActive={false} dot={false} />))}
            </AreaChart>
          </ResponsiveContainer>
        ) : (
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={(forecast?.corridor_next_12h || []).map((p: any) => ({ ...p, band: [p.band_low, p.band_high] }))} margin={{ top: 8, right: 4, left: -14, bottom: 0 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.09)" vertical={false} />
              <XAxis dataKey="hour" tick={{ fontSize: 9, fill: "#94a3b8" }} tickLine={false} axisLine={false} />
              <YAxis tick={{ fontSize: 9, fill: "#94a3b8" }} tickLine={false} axisLine={false} tickFormatter={(v) => `$${Math.round(Number(v) / 1000)}k`} />
              <Tooltip contentStyle={{ backgroundColor: "rgba(11, 18, 32, 0.95)", border: "1px solid rgba(56,189,248,0.3)", borderRadius: 12, fontSize: 11, color: "#f1f5f9" }} />
              <Area type="monotone" dataKey="band" stroke="none" fill="#38bdf8" fillOpacity={0.16} name="95% band" isAnimationActive={false} />
              <Area type="monotone" dataKey="forecast_outflow_usd" stroke="#38bdf8" strokeDasharray="5 3" strokeWidth={2.2} fill="none" name="Forecast outflow" isAnimationActive={false} />
            </AreaChart>
          </ResponsiveContainer>
        )}
      </div>
      {forecast?.accounts?.MTN_UG && (
        <div className="mt-1 flex flex-wrap items-center justify-between rounded-lg border border-sky-500/15 bg-sky-500/[0.04] px-2.5 py-1.5 text-[10px] text-muted-foreground">
          <span className="font-mono text-sky-300">{forecast.model_version}</span>
          <span>MTN 24h proj: <strong className="font-mono text-foreground">${Math.round(forecast.accounts.MTN_UG.projected_24h_usd).toLocaleString()}</strong> · {forecast.accounts.MTN_UG.real_tx_count} real ledger txs</span>
        </div>
      )}

      <div className="mt-4 border-t border-border/70 pt-3">
        <div className="mb-2 flex items-center justify-between text-[11px] font-semibold text-foreground">
          <span className="flex items-center gap-1.5"><Shield className="h-3.5 w-3.5 text-emerald-400" /> Circuit Breaker Health</span>
          <span className="font-mono text-[10px] font-normal text-muted-foreground">CLOSED · OPEN · HALF_OPEN</span>
        </div>
        <div className="space-y-1.5">
          {displayCircuits.map((c) => (
            <div key={c.rail} className="flex items-center justify-between rounded-lg bg-muted/30 px-2.5 py-1.5 text-[11px]">
              <div className="flex items-center gap-2">
                <span className={`h-2 w-2 rounded-full ${c.state === "OPEN" ? "bg-rose-400 animate-pulse" : c.state === "HALF_OPEN" ? "bg-amber-400" : "bg-emerald-400"}`} />
                <span className="font-mono text-[10px] font-medium text-foreground">{c.rail}</span>
              </div>
              <div className="flex items-center gap-2.5 text-[10px] text-muted-foreground">
                <span className="font-mono">{c.success_rate_pct}%</span>
                <span className={`rounded px-1.5 py-0.5 font-mono font-bold ${c.state === "OPEN" ? "bg-rose-500/15 text-rose-400" : "bg-emerald-500/10 text-emerald-400"}`}>
                  {c.state}
                </span>
                {c.state !== "CLOSED" && (
                  <button
                    onClick={() => onResetCircuit(c.rail)}
                    title="Manually reset / close circuit breaker"
                    className="rounded p-0.5 text-sky-400 hover:bg-sky-500/15"
                  >
                    <RotateCcw className="h-3 w-3" />
                  </button>
                )}
              </div>
            </div>
          ))}
        </div>
      </div>
    </Card>
  );
}
