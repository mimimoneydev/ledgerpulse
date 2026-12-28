"use client";

import { useState } from "react";
import { AlertTriangle, Loader2, ShieldCheck, Sparkles, Terminal } from "lucide-react";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { api, type DirectiveResponse } from "@/lib/api";
import { formatUsd } from "@/lib/formatters";

const EXAMPLES = [
  "Top up MTN with $12,000 avoiding banks within a $15,000 budget",
  "Move $8,500 to Airtel from USDC vault",
  "Boost M-Pesa Kenya by $6k with no bank transfers",
];

export function DirectiveBar() {
  const [text, setText] = useState(EXAMPLES[0]);
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState<DirectiveResponse | null>(null);

  async function submit() {
    if (!text.trim() || busy) return;
    setBusy(true);
    try {
      const r = await api.naturalDirective(text, true);
      setRes(r);
    } catch (e: any) {
      setRes({
        accepted: false, message: e?.message || "Request failed", directive: null,
        guardrail_notes: [], planner_mode: "error", prompt_injection_blocked: false, execution: null,
      });
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card className="border-emerald-500/20 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 text-xs font-semibold text-foreground">
          <Sparkles className="h-4 w-4 text-emerald-400" />
          Natural-Language Treasury Directive
          <span className="hidden rounded bg-emerald-500/10 px-1.5 py-0.5 font-mono text-[9px] text-emerald-300 md:inline">Pydantic TreasuryDirective · Tool-Bounded Planner</span>
        </div>
        <span className="text-[10px] text-muted-foreground">LLM planner (when key set) + zero-key parser · Policy Guard clamped</span>
      </div>

      <div className="mt-3 flex flex-col gap-2 sm:flex-row">
        <Input
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter") submit(); }}
          placeholder="e.g. Top up MTN with $12,000 avoiding banks…"
          className="h-10 flex-1 font-medium"
        />
        <Button onClick={submit} disabled={busy} className="shrink-0">
          {busy ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <Terminal className="mr-2 h-4 w-4" />}
          {busy ? "Planning…" : "Propose & Execute"}
        </Button>
      </div>

      <div className="mt-2.5 flex flex-wrap gap-1.5">
        {EXAMPLES.map((ex) => (
          <button key={ex} onClick={() => setText(ex)} className="rounded-full border border-border bg-muted/40 px-2.5 py-1 text-[10px] text-muted-foreground hover:border-emerald-500/40 hover:text-foreground">
            {ex}
          </button>
        ))}
      </div>

      {res && (
        <div className={`mt-3 rounded-xl border p-3 text-xs ${res.accepted ? "border-emerald-500/25 bg-emerald-500/[0.05]" : "border-rose-500/35 bg-rose-500/[0.08]"}`}>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className={`font-semibold ${res.accepted ? "text-emerald-300" : "text-rose-200"}`}>
              {res.accepted ? "Directive Validated & Dispatched Live" : res.prompt_injection_blocked ? "Directive Quarantined by Policy Guard" : "Directive Rejected"}
            </span>
            <Badge variant={res.accepted ? "success" : "danger"} className="normal-case font-mono">{res.planner_mode}</Badge>
          </div>
          <p className="mt-1.5 text-[11px] text-muted-foreground">{res.message}</p>
          {res.directive && (
            <div className="mt-2 flex flex-wrap gap-1.5 font-mono text-[10px]">
              <span className="rounded bg-background/70 px-2 py-1 text-foreground">Target: {res.directive.target_account_id}</span>
              <span className="rounded bg-background/70 px-2 py-1 text-emerald-300">Amount: {formatUsd(res.directive.amount_usd)}</span>
              <span className="rounded bg-background/70 px-2 py-1 text-sky-300">Budget cap: {formatUsd(res.directive.max_total_budget_usd)}</span>
              {res.directive.prefer_non_bank && <span className="rounded bg-amber-500/10 px-2 py-1 text-amber-300">NON-BANK PREFERRED</span>}
            </div>
          )}
          {res.guardrail_notes.length > 0 && (
            <div className="mt-2 space-y-1 text-[10px] text-amber-200/90">
              {res.guardrail_notes.slice(0, 3).map((n, i) => (
                <div key={i} className="flex items-center gap-1.5"><ShieldCheck className="h-3 w-3 shrink-0" /> {n}</div>
              ))}
            </div>
          )}
        </div>
      )}
    </Card>
  );
}
