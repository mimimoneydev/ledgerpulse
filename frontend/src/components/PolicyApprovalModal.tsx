"use client";

import { useEffect, useState } from "react";
import { ethers } from "ethers";
import { FileKey2, Fingerprint, Link2, Loader2, Lock, ShieldCheck, Wallet, AlertTriangle } from "lucide-react";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import type { Plan } from "@/lib/api";
import { api } from "@/lib/api";
import { formatCurrency, formatUsd, shortHash } from "@/lib/formatters";
import demoControllers from "@/lib/contracts/demoControllers.json";

type DemoController = { name: string; role: string; address: string; privateKey: string };
const CONTROLLERS = demoControllers as DemoController[];

interface Props {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  plan: Plan | null;
  onSubmit: (planId: string, body: { approved: boolean; comment: string; controller_address: string; signature: string; nonce: string; expires_at: number }) => Promise<void>;
}

export function PolicyApprovalModal({ open, onOpenChange, plan, onSubmit }: Props) {
  const [selectedIdx, setSelectedIdx] = useState(0);
  const [useMetaMask, setUseMetaMask] = useState(false);
  const [mmAddress, setMmAddress] = useState<string | null>(null);
  const [comment, setComment] = useState("Verified corridor liquidity plan against policy & treasury float requirements.");
  const [submitting, setSubmitting] = useState<null | "approve" | "reject">(null);
  const [error, setError] = useState<string | null>(null);
  const [signStatus, setSignStatus] = useState<string>("");

  useEffect(() => {
    if (open) {
      setError(null);
      setSignStatus("");
    }
  }, [open, plan?.plan_id]);

  async function connectMetaMask() {
    setError(null);
    const eth = (window as any).ethereum;
    if (!eth) {
      setError("MetaMask is not installed in this browser. Use built-in browser demo controller keys below — they sign with real secp256k1 ECDSA locally.");
      return;
    }
    const accts: string[] = await eth.request({ method: "eth_requestAccounts" });
    if (accts?.length) {
      setMmAddress(ethers.getAddress(accts[0]));
      setUseMetaMask(true);
      setSignStatus(`MetaMask connected: ${shortHash(ethers.getAddress(accts[0]), 10, 6)} — role will be checked on-chain in vault contract.`);
    }
  }

  async function handleSubmit(approved: boolean) {
    if (!plan) return;
    setSubmitting(approved ? "approve" : "reject");
    setError(null);
    try {
      setSignStatus("Fetching server-bound canonical batch digest…");
      const ch = await api.prepareApproval(plan.plan_id, approved);

      let signature = "";
      let controllerAddress = "";
      if (useMetaMask && mmAddress) {
        setSignStatus("Confirm signature in MetaMask…");
        signature = await (window as any).ethereum.request({ method: "personal_sign", params: [ch.digest, mmAddress] });
        controllerAddress = ethers.getAddress(mmAddress);
      } else {
        const ctrl = CONTROLLERS[selectedIdx] || CONTROLLERS[0];
        const wallet = new ethers.Wallet(ctrl.privateKey);
        if (wallet.address.toLowerCase() !== ctrl.address.toLowerCase()) {
          throw new Error("Controller key/address mismatch");
        }
        setSignStatus("Signing EIP-191 digest locally with browser controller key (key never sent to server)…");
        signature = await wallet.signMessage(ethers.getBytes(ch.digest));
        controllerAddress = wallet.address;
      }

      setSignStatus("Submitting ECDSA signature — verifying recovery + on-chain RBAC + resuming checkpoint…");
      await onSubmit(plan.plan_id, {
        approved,
        comment,
        controller_address: controllerAddress,
        signature,
        nonce: ch.nonce,
        expires_at: ch.expires_at,
      });
      onOpenChange(false);
    } catch (e: any) {
      setError(e?.message || "Action failed");
      setSignStatus("");
    } finally {
      setSubmitting(null);
    }
  }

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!submitting) onOpenChange(o); }}>
      <DialogContent className="border-amber-500/25">
        <div className="border-b border-white/10 bg-gradient-to-r from-amber-500/15 via-emerald-500/5 to-transparent px-6 py-5">
          <div className="flex items-center gap-3">
            <div className="flex h-12 w-12 items-center justify-center rounded-2xl border border-amber-500/40 bg-amber-500/15 text-amber-300 shadow-lg shadow-amber-500/10">
              <Fingerprint className="h-6 w-6" />
            </div>
            <div>
              <DialogTitle className="text-base font-bold text-white">Cryptographic Human Sign-Off Required</DialogTitle>
              <DialogDescription className="mt-0.5 text-xs text-slate-400">
                LangGraph interrupt() checkpoint suspended · aggregate exceeds $5,000 ceiling · secp256k1 ECDSA verified on-chain
              </DialogDescription>
            </div>
          </div>
        </div>

        {plan && (
          <div className="space-y-5 px-6 py-5">
            <div className="grid grid-cols-3 gap-3">
              <div className="rounded-xl border border-white/10 bg-white/[0.03] p-3">
                <div className="text-[10px] uppercase tracking-wider text-slate-400">Exact Approved Total</div>
                <div className="mt-1 font-mono text-lg font-bold text-emerald-400">{formatUsd(plan.total_usd)}</div>
              </div>
              <div className="rounded-xl border border-white/10 bg-white/[0.03] p-3">
                <div className="text-[10px] uppercase tracking-wider text-slate-400">Route Legs</div>
                <div className="mt-1 font-mono text-lg font-bold text-white">{plan.routes.length}</div>
              </div>
              <div className="rounded-xl border border-white/10 bg-white/[0.03] p-3">
                <div className="text-[10px] uppercase tracking-wider text-slate-400">Total Tranches</div>
                <div className="mt-1 font-mono text-lg font-bold text-white">
                  {plan.routes.reduce((acc, r) => acc + r.tranche_count, 0)}
                </div>
              </div>
            </div>

            <div className="space-y-1.5 rounded-xl border border-white/10 bg-[#070c16] p-3 font-mono text-[11px] text-slate-400">
              <div className="flex items-center justify-between">
                <span>Plan ID:</span>
                <span className="font-semibold text-slate-200">{plan.plan_id}</span>
              </div>
              <div className="flex items-center justify-between gap-2">
                <span>Tranche-Bound Batch ID:</span>
                <span className="text-amber-200">{shortHash(plan.admin_batch_id, 12, 10)}</span>
              </div>
            </div>

            <div>
              <div className="mb-2 text-xs font-semibold text-slate-200">Proposed Execution Legs (tranche sums == leg totals)</div>
              <div className="max-h-32 space-y-1.5 overflow-y-auto pr-1">
                {plan.routes.map((r) => (
                  <div key={r.step_id} className="flex items-center justify-between rounded-lg border border-white/10 bg-white/[0.02] px-3 py-2 text-xs">
                    <div>
                      <span className="font-mono font-semibold text-white">{r.from_account_id}</span>
                      <span className="mx-2 text-slate-500">→</span>
                      <span className="font-mono font-semibold text-emerald-300">{r.to_account_id}</span>
                      <span className="ml-2 text-[10px] text-slate-400">
                        ({r.tranche_count} × ≤ {formatCurrency(r.tranche_cap, r.currency, true)})
                      </span>
                    </div>
                    <span className="font-mono font-semibold text-emerald-300">{formatUsd(r.amount_usd)}</span>
                  </div>
                ))}
              </div>
            </div>

            {/* Controller wallet identity selection — roles are READ-ONLY from on-chain directory */}
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <label className="text-xs font-semibold text-slate-200">Controller Signing Identity (role verified on-chain)</label>
                <Button variant="ghost" size="sm" onClick={connectMetaMask} className="h-7 px-2 text-[10px] text-sky-300">
                  <Wallet className="mr-1 h-3 w-3" /> Connect MetaMask
                </Button>
              </div>

              <div className="space-y-1.5">
                {CONTROLLERS.map((c, i) => {
                  const active = !useMetaMask && selectedIdx === i;
                  const isViewer = c.role === "VIEWER";
                  return (
                    <button
                      key={c.address}
                      type="button"
                      onClick={() => { setUseMetaMask(false); setSelectedIdx(i); setError(null); }}
                      className={`flex w-full items-center justify-between rounded-xl border px-3 py-2 text-left transition-colors ${
                        active ? "border-emerald-500/60 bg-emerald-500/10" : "border-white/10 bg-white/[0.02] hover:border-white/25"
                      }`}
                    >
                      <div>
                        <div className="text-xs font-semibold text-white">{c.name}</div>
                        <div className="font-mono text-[10px] text-slate-400">{shortHash(c.address, 10, 8)}</div>
                      </div>
                      <Badge variant={isViewer ? "danger" : "success"}>{c.role}</Badge>
                    </button>
                  );
                })}
                {useMetaMask && mmAddress && (
                  <div className="flex items-center justify-between rounded-xl border border-sky-500/50 bg-sky-500/10 px-3 py-2">
                    <span className="font-mono text-xs text-sky-100">{shortHash(mmAddress, 10, 8)} (MetaMask)</span>
                    <Badge variant="info">ON-CHAIN ROLE CHECK</Badge>
                  </div>
                )}
              </div>

              {(!useMetaMask && (CONTROLLERS[selectedIdx]?.role === "VIEWER")) && (
                <div className="flex items-start gap-2 rounded-lg bg-rose-500/10 px-3 py-2 text-[11px] text-rose-200">
                  <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                  <span>RBAC test wallet: signs a mathematically valid ECDSA signature, but Solidity rejects role &apos;VIEWER&apos; on-chain.</span>
                </div>
              )}

              <div>
                <label className="mb-1 block text-[11px] font-medium text-slate-300">Sign-off Memo</label>
                <Input value={comment} onChange={(e) => setComment(e.target.value)} className="border-white/15 bg-white/[0.04] text-white" />
              </div>
            </div>

            <div className="space-y-2 rounded-xl border border-emerald-500/20 bg-emerald-500/[0.06] p-3 text-[11px] text-emerald-100/85">
              <div className="flex items-center gap-2 font-semibold text-emerald-300">
                <ShieldCheck className="h-4 w-4" /> Non-Repudiable On-Chain Envelope
              </div>
              <div className="flex items-start gap-2 text-slate-300">
                <FileKey2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-400" />
                <span>Your browser signs the server-computed EIP-191 digest with <strong className="text-white">secp256k1 ECDSA</strong>. Private key never leaves your wallet.</span>
              </div>
              <div className="flex items-start gap-2 text-slate-300">
                <Link2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-sky-400" />
                <span>Vault executes <code className="rounded bg-white/10 px-1 font-mono text-[10px] text-sky-200">submitBatchApprovalWithSignature</code> — Solidity <code className="font-mono text-[10px]">ECDSA.recover</code> verifies signer &amp; on-chain role. Backend only pays relayer gas.</span>
              </div>
            </div>

            {signStatus && (
              <div className="rounded-lg bg-sky-500/10 px-3 py-2 font-mono text-[11px] text-sky-200">{signStatus}</div>
            )}

            {error && (
              <div className="flex items-center gap-2 rounded-xl border border-rose-500/40 bg-rose-500/15 px-3 py-2.5 text-xs font-medium text-rose-200">
                <Lock className="h-4 w-4 shrink-0" />
                {error}
              </div>
            )}

            <div className="flex items-center justify-end gap-3 border-t border-white/10 pt-4">
              <Button
                variant="outline"
                disabled={!!submitting}
                onClick={() => handleSubmit(false)}
                className="border-rose-500/35 text-rose-300 hover:bg-rose-500/10"
              >
                {submitting === "reject" ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
                Reject Plan
              </Button>
              <Button
                disabled={!!submitting}
                onClick={() => handleSubmit(true)}
                className="bg-gradient-to-r from-emerald-500 to-teal-400 font-semibold text-slate-950 hover:from-emerald-400 hover:to-teal-300"
              >
                {submitting === "approve" ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <Fingerprint className="mr-2 h-4 w-4" />}
                Sign &amp; Execute Sweep
              </Button>
            </div>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
