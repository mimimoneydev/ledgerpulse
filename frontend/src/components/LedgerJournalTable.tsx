"use client";

import { useState } from "react";
import { BookOpenCheck, CheckCircle2, Copy, Hash, ShieldCheck } from "lucide-react";
import { Card } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import type { JournalEntry } from "@/lib/api";
import { formatNumber, formatTime, shortHash } from "@/lib/formatters";

interface Props {
  journals: JournalEntry[];
  verifyData: Record<string, any> | null;
  proofOpen: boolean;
  onProofOpen: (open: boolean) => void;
  onVerify: () => Promise<void>;
}

export function LedgerJournalTable({ journals, verifyData, proofOpen, onProofOpen, onVerify }: Props) {
  const [currency, setCurrency] = useState("ALL");
  const [direction, setDirection] = useState<"ALL" | "DEBIT" | "CREDIT">("ALL");
  const [copied, setCopied] = useState<string | null>(null);

  const filtered = journals.filter(
    (j) => (currency === "ALL" || j.currency === currency) && (direction === "ALL" || j.direction === direction)
  );

  return (
    <>
      <Card className="flex flex-col overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border/70 px-5 py-4">
          <div>
            <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
              <BookOpenCheck className="h-4 w-4 text-emerald-400" />
              Immutable Double-Entry Journal
            </h2>
            <p className="mt-0.5 text-xs text-muted-foreground">Atomic paired DEBIT / CREDIT postings · SHA-256 hash chain</p>
          </div>
          <Button variant="outline" size="sm" onClick={() => onProofOpen(true)} className="text-[11px]">
            <ShieldCheck className="mr-1.5 h-3.5 w-3.5 text-emerald-400" /> Merkle Proof
          </Button>
        </div>

        {/* Filters */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/50 px-5 py-2.5">
          <div className="flex gap-1">
            {["ALL", "UGX", "KES", "USDC"].map((c) => (
              <button
                key={c}
                onClick={() => setCurrency(c)}
                className={`rounded-md px-2 py-1 font-mono text-[10px] font-semibold transition-colors ${currency === c ? "bg-emerald-500/15 text-emerald-300" : "text-muted-foreground hover:bg-muted/60"}`}
              >
                {c}
              </button>
            ))}
          </div>
          <div className="flex gap-1">
            {(["ALL", "DEBIT", "CREDIT"] as const).map((d) => (
              <button
                key={d}
                onClick={() => setDirection(d)}
                className={`rounded-md px-2 py-1 font-mono text-[10px] font-semibold transition-colors ${direction === d ? "bg-muted text-foreground" : "text-muted-foreground"}`}
              >
                {d}
              </button>
            ))}
          </div>
        </div>

        <div className="max-h-[430px] overflow-auto">
          <table className="w-full text-left text-xs">
            <thead className="sticky top-0 z-10 bg-card text-[10px] uppercase tracking-wider text-muted-foreground">
              <tr className="border-b border-border">
                <th className="px-4 py-2.5 font-medium">Time / Ref</th>
                <th className="px-2 py-2.5 font-medium">Account</th>
                <th className="px-2 py-2.5 font-medium">Dir</th>
                <th className="px-2 py-2.5 text-right font-medium">Amount</th>
                <th className="px-4 py-2.5 font-medium">SHA-256 Idempotency / Hash</th>
              </tr>
            </thead>
            <tbody className="font-mono text-[11px]">
              {filtered.slice(0, 70).map((e) => {
                const isDebit = e.direction === "DEBIT";
                const isSystem = e.account_id.startsWith("EQ_") || e.account_id.startsWith("FX_") || e.account_id.startsWith("SUSPENSE_");
                return (
                  <tr key={e.id} className="border-b border-border/40 transition-colors hover:bg-muted/30">
                    <td className="px-4 py-2">
                      <div className="text-foreground/90">{formatTime(e.created_at)}</div>
                      <div className="text-[10px] text-muted-foreground">{e.reference}</div>
                    </td>
                    <td className="px-2 py-2">
                      <span className={`rounded px-1.5 py-0.5 text-[10px] ${isSystem ? "bg-muted/60 text-muted-foreground" : "bg-sky-500/10 text-sky-300"}`}>
                        {e.account_id}
                      </span>
                    </td>
                    <td className="px-2 py-2">
                      <span className={`rounded px-1.5 py-0.5 text-[9px] font-bold ${isDebit ? "bg-rose-500/12 text-rose-300" : "bg-emerald-500/12 text-emerald-300"}`}>
                        {e.direction}
                      </span>
                    </td>
                    <td className={`px-2 py-2 text-right font-semibold ${isDebit ? "text-rose-200" : "text-emerald-200"}`}>
                      {isDebit ? "-" : "+"}{formatNumber(e.amount, e.currency === "USDC" ? 2 : 0)} <span className="text-[9px] text-muted-foreground">{e.currency}</span>
                    </td>
                    <td className="px-4 py-2">
                      <button
                        title={`Idempotency: ${e.idempotency_key}\nEntry SHA-256: ${e.entry_hash}\nPrev: ${e.prev_hash}\nClick to copy idempotency key`}
                        onClick={() => {
                          navigator.clipboard?.writeText(e.idempotency_key);
                          setCopied(e.idempotency_key);
                          setTimeout(() => setCopied(null), 1200);
                        }}
                        className="flex items-center gap-1.5 text-left text-muted-foreground hover:text-emerald-300"
                      >
                        {copied === e.idempotency_key ? <CheckCircle2 className="h-3 w-3 text-emerald-400" /> : <Copy className="h-3 w-3 opacity-50" />}
                        <span>{shortHash(e.idempotency_key, 10, 6)}</span>
                      </button>
                      <div className="mt-0.5 text-[9px] text-muted-foreground/70">link {shortHash(e.entry_hash, 8, 4)}</div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </Card>

      {/* Merkle / Ledger Integrity Modal */}
      <Dialog open={proofOpen} onOpenChange={onProofOpen}>
        <DialogContent>
          <div className="border-b border-white/10 bg-emerald-500/10 px-6 py-5">
            <div className="flex items-center gap-3">
              <ShieldCheck className="h-7 w-7 text-emerald-400" />
              <div>
                <DialogTitle className="text-base font-bold text-white">Mathematical Ledger Proof</DialogTitle>
                <DialogDescription className="text-xs text-emerald-100/80">GET /api/ledger/verify · SQLite WAL + SHA-256 chain</DialogDescription>
              </div>
            </div>
          </div>
          <div className="space-y-4 px-6 py-5 text-white">
            {verifyData ? (
              <>
                <div className="grid grid-cols-3 gap-2.5 text-center">
                  <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-3">
                    <CheckCircle2 className="mx-auto h-5 w-5 text-emerald-400" />
                    <div className="mt-1 text-[11px] font-semibold">{verifyData.balanced ? "BALANCED" : "IMBALANCED"}</div>
                    <div className="text-[10px] text-slate-400">Σ Debits = Σ Credits</div>
                  </div>
                  <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-3">
                    <CheckCircle2 className="mx-auto h-5 w-5 text-emerald-400" />
                    <div className="mt-1 text-[11px] font-semibold">{verifyData.hash_chain_valid ? "VALID CHAIN" : "BROKEN"}</div>
                    <div className="text-[10px] text-slate-400">Hash linkage intact</div>
                  </div>
                  <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-3">
                    <CheckCircle2 className="mx-auto h-5 w-5 text-emerald-400" />
                    <div className="mt-1 text-[11px] font-semibold">{verifyData.balances_reconciled ? "RECONCILED" : "MISMATCH"}</div>
                    <div className="text-[10px] text-slate-400">Balances match books</div>
                  </div>
                </div>

                <div className="rounded-xl border border-white/10 bg-[#070c16] p-3">
                  <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-emerald-300"><Hash className="h-3.5 w-3.5" /> Per-Currency Invariant</div>
                  <div className="space-y-1.5 font-mono text-[11px]">
                    {Object.entries(verifyData.currencies || {}).map(([cur, info]: [string, any]) => (
                      <div key={cur} className="flex items-center justify-between border-b border-white/5 pb-1.5 last:border-0 last:pb-0">
                        <span className="font-bold text-white">{cur}</span>
                        <span className="text-slate-300">D: {Number(info.debits).toLocaleString()}</span>
                        <span className="text-slate-300">C: {Number(info.credits).toLocaleString()}</span>
                        <span className="font-bold text-emerald-400">Δ {info.difference}</span>
                      </div>
                    ))}
                  </div>
                </div>

                <div className="space-y-2 font-mono text-[10px] text-slate-400">
                  <div className="rounded-lg bg-white/5 p-2.5">
                    <div className="mb-1 text-slate-300">Merkle Audit Root ({verifyData.total_journal_entries} entries)</div>
                    <div className="break-all text-emerald-300">{verifyData.merkle_root}</div>
                  </div>
                  <div className="rounded-lg bg-white/5 p-2.5">
                    <div className="mb-1 text-slate-300">Audit Root SHA-256</div>
                    <div className="break-all text-sky-300">{verifyData.audit_root_sha256}</div>
                  </div>
                </div>

                <Button onClick={onVerify} variant="secondary" className="w-full">Re-Run Ledger Verification</Button>
              </>
            ) : (
              <div className="py-6 text-center text-xs text-slate-400">Loading verification proof…</div>
            )}
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}
