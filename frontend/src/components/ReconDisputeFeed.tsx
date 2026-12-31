"use client";

import { useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { Bot, CheckCircle2, ChevronDown, Download, FileJson, GitCompareArrows, Loader2, Radio, Send, ShieldAlert, Sparkles } from "lucide-react";
import { Card } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import type { AuditLog, Dispute } from "@/lib/api";
import { api, type InvestigationResponse } from "@/lib/api";
import { formatCurrency, formatTime } from "@/lib/formatters";

interface Props {
  disputes: Dispute[];
  auditLogs: AuditLog[];
}

export function ReconDisputeFeed({ disputes, auditLogs }: Props) {
  const [tab, setTab] = useState<"RECON" | "AUDIT">("RECON");
  const [expanded, setExpanded] = useState<string | null>(null);
  const [hookText, setHookText] = useState("USSD confirmed amount 540 USDC ref MTN-EXT9999");
  const [hookSecret, setHookSecret] = useState("ledgerpulse-webhook-dev-secret");
  const [hookStatus, setHookStatus] = useState<string | null>(null);
  const [showHookLab, setShowHookLab] = useState(false);
  const [invMap, setInvMap] = useState<Record<string, InvestigationResponse>>({});
  const [invBusy, setInvBusy] = useState<string | null>(null);

  async function investigate(id: string, autoApply: boolean) {
    if (invBusy) return;
    setInvBusy(id + (autoApply ? ":apply" : ":review"));
    try {
      const out = await api.investigateDispute(id, autoApply);
      setInvMap((m) => ({ ...m, [id]: out }));
    } catch (e: any) {
      setInvMap((m) => ({
        ...m,
        [id]: {
          incident_id: id, verdict: { action: "ESCALATE", matched_receipt_id: null, confidence: 0, rationale: e?.message || "Investigation failed", evidence: [] },
          verdict_source: "error", planner_mode: "error", llm_used: false, deterministic_score: 0, candidates: [],
          applied: false, apply_reason: e?.message || "Investigation failed", latency_ms: 0,
        },
      }));
    } finally {
      setInvBusy(null);
    }
  }

  async function sendWebhook() {
    try {
      const out = await api.postWebhookSms({ text: hookText, currency: "USDC" }, hookSecret);
      setHookStatus(`${out.accepted ? "INGESTED" : "QUARANTINED"}: ${out.message} (recon healed ${out.recon?.reconciled_count ?? 0})`);
    } catch (e: any) {
      setHookStatus(`ERROR: ${e.message}`);
    }
  }

  const activeCount = disputes.filter((d) => d.status === "DISPUTE_FILED" || d.status === "AMBIGUOUS_TIMEOUT").length;
  const healedCount = disputes.filter((d) => d.status === "RECONCILED").length;

  return (
    <Card className="flex flex-col overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/70 px-5 py-4">
        <div>
          <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
            <GitCompareArrows className="h-4 w-4 text-teal-400" />
            Reconciliation & Dispute Engine
          </h2>
          <p className="mt-0.5 text-xs text-muted-foreground">Fuzzy USSD matching & auto-generated telco DisputePackets</p>
        </div>
        <div className="flex rounded-lg border border-border bg-muted/40 p-0.5">
          <button
            onClick={() => setTab("RECON")}
            className={`rounded-md px-2.5 py-1 text-[10px] font-semibold transition-colors ${tab === "RECON" ? "bg-card text-foreground shadow" : "text-muted-foreground"}`}
          >
            Incidents ({disputes.length})
          </button>
          <button
            onClick={() => setTab("AUDIT")}
            className={`rounded-md px-2.5 py-1 text-[10px] font-semibold transition-colors ${tab === "AUDIT" ? "bg-card text-foreground shadow" : "text-muted-foreground"}`}
          >
            Audit Log ({auditLogs.length})
          </button>
        </div>
      </div>

      {tab === "RECON" ? (
        <>
          <div className="grid grid-cols-3 gap-2 px-5 pt-3.5 text-center text-[11px]">
            <div className="rounded-lg border border-emerald-500/20 bg-emerald-500/[0.06] py-2">
              <div className="font-mono text-base font-bold text-emerald-300">{healedCount}</div>
              <div className="text-[10px] text-muted-foreground">Auto-Healed</div>
            </div>
            <div className="rounded-lg border border-amber-500/20 bg-amber-500/[0.06] py-2">
              <div className="font-mono text-base font-bold text-amber-300">{activeCount}</div>
              <div className="text-[10px] text-muted-foreground">Disputes Escalated</div>
            </div>
            <div className="rounded-lg border border-border bg-muted/20 py-2">
              <div className="font-mono text-base font-bold text-foreground">≥ 0.92</div>
              <div className="text-[10px] text-muted-foreground">Fuzzy Threshold</div>
            </div>
          </div>

          <div className="px-5 pt-2.5">
            <button onClick={() => setShowHookLab((s) => !s)} className="flex items-center gap-1.5 text-[10px] font-semibold text-sky-300 hover:underline">
              <Radio className="h-3 w-3" /> {showHookLab ? "Hide" : "Open"} Authenticated Webhook Lab (/api/webhooks/sms)
            </button>
            {showHookLab && (
              <div className="mt-2 space-y-1.5 rounded-xl border border-sky-500/20 bg-sky-500/[0.04] p-2.5 text-[10px]">
                <input value={hookText} onChange={(e) => setHookText(e.target.value)} className="w-full rounded border border-border bg-background px-2 py-1.5 font-mono text-[10px]" placeholder="USSD callback text" />
                <div className="flex gap-1.5">
                  <input value={hookSecret} onChange={(e) => setHookSecret(e.target.value)} className="flex-1 rounded border border-border bg-background px-2 py-1 font-mono text-[10px]" placeholder="X-Webhook-Secret" />
                  <button onClick={sendWebhook} className="inline-flex items-center gap-1 rounded bg-sky-500 px-2.5 py-1 font-bold text-slate-950"><Send className="h-3 w-3" /> POST</button>
                </div>
                {hookStatus && <div className="text-[9.5px] text-sky-200">{hookStatus}</div>}
              </div>
            )}
          </div>

          <div className="max-h-[410px] space-y-2.5 overflow-y-auto p-5">
            <AnimatePresence initial={false}>
              {disputes.length === 0 && (
                <div className="rounded-xl border border-dashed border-border py-10 text-center text-xs text-muted-foreground">
                  <Sparkles className="mx-auto mb-2 h-6 w-6 text-emerald-400/50" />
                  No reconciliation exceptions yet.<br />Trigger <strong>Telco Timeout</strong> to watch fuzzy USSD self-healing & dispute briefs in action.
                </div>
              )}
              {disputes.map((d) => {
                const isHealed = d.status === "RECONCILED";
                const isDisputed = d.status === "DISPUTE_FILED";
                const isOpen = expanded === d.id;
                const inv: InvestigationResponse | undefined = invMap[d.id] || (d.dispute_packet?.investigation as InvestigationResponse | undefined);
                const invBusyHere = invBusy?.startsWith(d.id);
                return (
                  <motion.div
                    key={d.id}
                    layout
                    initial={{ opacity: 0, y: 6 }}
                    animate={{ opacity: 1, y: 0 }}
                    className={`rounded-xl border p-3 transition-colors ${
                      isHealed ? "border-emerald-500/25 bg-emerald-500/[0.04]" : isDisputed ? "border-amber-500/25 bg-amber-500/[0.04]" : "border-orange-500/30 bg-orange-500/[0.05]"
                    }`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <div className="flex items-center gap-2">
                          <span className="font-mono text-[10px] font-semibold text-muted-foreground">{d.id}</span>
                          <Badge variant={isHealed ? "success" : isDisputed ? "warning" : "danger"}>
                            {isHealed ? "RECONCILED" : isDisputed ? "DISPUTE FILED" : d.status}
                          </Badge>
                        </div>
                        <div className="mt-1.5 font-mono text-sm font-semibold text-foreground">
                          {formatCurrency(d.amount, d.currency)} <span className="text-[11px] font-normal text-muted-foreground">· {d.rail}</span>
                        </div>
                      </div>
                      <div className="text-right font-mono text-[10px] text-muted-foreground">
                        {formatTime(d.created_at)}
                        {d.fuzzy_score > 0 && <div className="mt-1 text-teal-300">score {d.fuzzy_score.toFixed(3)}</div>}
                      </div>
                    </div>

                    {isHealed && d.matched_callback_ref && (
                      <div className="mt-2 rounded-lg bg-emerald-500/10 px-2.5 py-1.5 font-mono text-[10px] text-emerald-300">
                        {d.transaction_ref} ⇄ matched USSD {d.matched_callback_ref}
                      </div>
                    )}

                    {isDisputed && (
                      <div className="mt-2.5 flex flex-wrap items-center gap-2">
                        <a
                          href={api.disputeBriefUrl(d.id)}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex items-center gap-1.5 rounded-lg bg-amber-500 px-2.5 py-1.5 text-[10px] font-bold text-slate-950 transition-colors hover:bg-amber-400"
                        >
                          <Download className="h-3 w-3" /> Download Dispute Brief
                        </a>
                        <button
                          onClick={() => setExpanded(isOpen ? null : d.id)}
                          className="inline-flex items-center gap-1 rounded-lg border border-border bg-background/50 px-2.5 py-1.5 text-[10px] font-medium text-muted-foreground hover:text-foreground"
                        >
                          <FileJson className="h-3 w-3" /> DisputePacket JSON
                          <ChevronDown className={`h-3 w-3 transition-transform ${isOpen ? "rotate-180" : ""}`} />
                        </button>
                        <button
                          onClick={() => investigate(d.id, false)}
                          disabled={!!invBusyHere}
                          className="inline-flex items-center gap-1.5 rounded-lg border border-fuchsia-500/40 bg-fuchsia-500/10 px-2.5 py-1.5 text-[10px] font-bold text-fuchsia-200 transition-colors hover:bg-fuchsia-500/20 disabled:opacity-60"
                        >
                          {invBusyHere ? <Loader2 className="h-3 w-3 animate-spin" /> : <Bot className="h-3 w-3" />} Investigate (LLM)
                        </button>
                      </div>
                    )}

                    {!isHealed && inv && (
                      <div className="mt-2.5 rounded-lg border border-fuchsia-500/25 bg-fuchsia-500/[0.05] p-2.5 text-[10px]">
                        <div className="flex flex-wrap items-center justify-between gap-1.5">
                          <span className="flex items-center gap-1.5 font-semibold text-fuchsia-200">
                            <Bot className="h-3 w-3" /> Recon Investigator verdict
                          </span>
                          <div className="flex items-center gap-1.5">
                            <span className={`rounded px-1.5 py-0.5 font-mono text-[9px] font-bold ${inv.verdict.action === "MATCH" ? "bg-emerald-500/20 text-emerald-300" : inv.verdict.action === "REFUND" ? "bg-rose-500/20 text-rose-300" : "bg-amber-500/20 text-amber-300"}`}>
                              {inv.verdict.action}
                            </span>
                            <span className="font-mono text-[9px] text-muted-foreground">conf {(inv.verdict.confidence * 100).toFixed(0)}% · det {inv.deterministic_score.toFixed(3)}</span>
                          </div>
                        </div>
                        <p className="mt-1 text-[10px] leading-relaxed text-slate-300">{inv.verdict.rationale}</p>
                        {inv.verdict.evidence.length > 0 && (
                          <div className="mt-1.5 flex flex-wrap gap-1">
                            {inv.verdict.evidence.map((ev, i) => (
                              <span key={i} className="rounded bg-background/70 px-1.5 py-0.5 font-mono text-[9px] text-slate-400">{ev}</span>
                            ))}
                          </div>
                        )}
                        <div className="mt-1.5 flex flex-wrap items-center justify-between gap-1.5 font-mono text-[9px] text-muted-foreground">
                          <span>source: {inv.verdict_source} · {inv.latency_ms}ms{inv.fallback_reason ? " · fallback" : ""}</span>
                          {inv.applied ? (
                            <span className="flex items-center gap-1 font-bold text-emerald-300"><CheckCircle2 className="h-3 w-3" /> SUSPENSE RELEASED</span>
                          ) : inv.verdict.action === "MATCH" ? (
                            <button
                              onClick={() => investigate(d.id, true)}
                              disabled={!!invBusyHere}
                              className="rounded bg-emerald-500 px-2 py-1 font-bold text-slate-950 hover:bg-emerald-400 disabled:opacity-60"
                            >
                              {invBusyHere ? "Releasing…" : "Apply & Release Suspense"}
                            </button>
                          ) : (
                            <span className="text-amber-300/80">suspense held — {inv.apply_reason}</span>
                          )}
                        </div>
                        {inv.applied && <div className="mt-1 text-[9.5px] text-emerald-300">{inv.apply_reason}</div>}
                      </div>
                    )}

                    {isOpen && d.dispute_packet && (
                      <pre className="mt-2 max-h-48 overflow-auto rounded-lg bg-[#060b14] p-2.5 font-mono text-[9.5px] leading-relaxed text-slate-300">
                        {JSON.stringify(d.dispute_packet, null, 2)}
                      </pre>
                    )}
                  </motion.div>
                );
              })}
            </AnimatePresence>
          </div>
        </>
      ) : (
        <div className="max-h-[468px] space-y-2 overflow-y-auto p-5">
          {auditLogs.map((a) => (
            <div
              key={a.id}
              className={`rounded-xl border p-2.5 text-xs ${
                a.severity === "CRITICAL" ? "border-rose-500/30 bg-rose-500/[0.06]" : a.severity === "WARN" ? "border-amber-500/25 bg-amber-500/[0.05]" : "border-border bg-background/30"
              }`}
            >
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  {a.severity === "CRITICAL" ? <ShieldAlert className="h-3.5 w-3.5 text-rose-400" /> : <span className={`h-2 w-2 rounded-full ${a.severity === "WARN" ? "bg-amber-400" : "bg-emerald-400"}`} />}
                  <span className="font-mono text-[10px] font-bold text-foreground">{a.action}</span>
                </div>
                <span className="font-mono text-[10px] text-muted-foreground">{formatTime(a.created_at)}</span>
              </div>
              <p className="mt-1 text-[11px] leading-relaxed text-muted-foreground">{a.detail}</p>
              <div className="mt-1 font-mono text-[9px] text-muted-foreground/70">{a.actor} · {a.category}</div>
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}
