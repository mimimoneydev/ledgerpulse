"""LLM Recon Investigator — reasons over a DisputePacket, the open suspense leg and candidate receipts.

Produces a structured verdict (MATCH / ESCALATE / REFUND) with evidence and confidence. The LLM is an
advisor: suspense can ONLY be released when the deterministic matcher independently agrees (score >= 0.92,
same receipt id, same currency) — the model can never release funds on its own. Zero-key mode uses a
deterministic investigator that explains the best candidate score.
"""
from __future__ import annotations

import json
import os
import time
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select

from ..config import settings
from ..database import SessionLocal, ledger_write_lock, write_audit
from ..models import Incident, PaymentTransaction, ReconReceipt
from ..runtime import bus
from ..serializers import dispute_to_dict, journal_to_dict
from .llm_client import detect_llm_mode
from .llm_supervisor import _base_url, _extract_json
from .recon_agent import MATCH_THRESHOLD, release_suspense_for_transaction, score_receipt_candidate

INVESTIGATOR_SYSTEM_PROMPT = (
    "You are the LedgerPulse Reconciliation Investigator. You receive one disputed treasury payout that timed out "
    "in suspense plus candidate callback receipts. Decide whether a candidate receipt is the same payment. "
    "Scoring guidance: reference similarity matters most, then exact amount, then rail match. Only recommend MATCH "
    "when you are confident the receipt corresponds to this payout; otherwise recommend ESCALATE (ask telco ops) or REFUND. "
    "Respond with ONLY strict JSON: "
    '{"action": "MATCH"|"ESCALATE"|"REFUND", "matched_receipt_id": integer|null, "confidence": number 0..1, '
    '"rationale": string (<= 350 chars), "evidence": string[] (<= 5 short items)}.'
)


class InvestigatorVerdict(BaseModel):
    model_config = ConfigDict(extra="ignore")

    action: Literal["MATCH", "ESCALATE", "REFUND"]
    matched_receipt_id: int | None = None
    confidence: float = Field(ge=0.0, le=1.0)
    rationale: str = Field(default="", max_length=400)
    evidence: list[str] = Field(default_factory=list, max_length=5)

    @field_validator("evidence")
    @classmethod
    def _trim_evidence(cls, v: list[str]) -> list[str]:
        return [str(x)[:200] for x in v][:5]


async def _call_llm(context: dict[str, Any], mode: dict[str, Any], transport: httpx.AsyncBaseTransport | None) -> str:
    user = json.dumps(context, default=str)[:7000]
    timeout = 30.0
    if mode["provider"] == "openai":
        api_key = os.getenv("OPENAI_API_KEY", settings.OPENAI_API_KEY or "")
        url = f"{_base_url('openai')}/chat/completions"
        async with httpx.AsyncClient(timeout=timeout, transport=transport, trust_env=False) as client:
            r = await client.post(url, headers={"Authorization": f"Bearer {api_key}"}, json={
                "model": mode["model"], "response_format": {"type": "json_object"}, "temperature": 0,
                "messages": [{"role": "system", "content": INVESTIGATOR_SYSTEM_PROMPT}, {"role": "user", "content": user}],
            })
            r.raise_for_status()
            return str(r.json()["choices"][0]["message"]["content"])
    if mode["provider"] == "anthropic":
        api_key = os.getenv("ANTHROPIC_API_KEY", settings.ANTHROPIC_API_KEY or "")
        url = f"{_base_url('anthropic')}/v1/messages"
        async with httpx.AsyncClient(timeout=timeout, transport=transport, trust_env=False) as client:
            r = await client.post(url, headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"}, json={
                "model": mode["model"], "max_tokens": 500, "system": INVESTIGATOR_SYSTEM_PROMPT, "temperature": 0,
                "messages": [{"role": "user", "content": user}],
            })
            r.raise_for_status()
            return "".join(b.get("text", "") for b in r.json().get("content", []) if b.get("type") == "text")
    api_key = os.getenv("GEMINI_API_KEY", settings.GEMINI_API_KEY or "")
    url = f"{_base_url('gemini')}/v1beta/models/{mode['model']}:generateContent?key={api_key}"
    async with httpx.AsyncClient(timeout=timeout, transport=transport, trust_env=False) as client:
        r = await client.post(url, json={
            "systemInstruction": {"parts": [{"text": INVESTIGATOR_SYSTEM_PROMPT}]},
            "contents": [{"parts": [{"text": user}]}],
            "generationConfig": {"response_mime_type": "application/json", "temperature": 0},
        })
        r.raise_for_status()
        return str(r.json()["candidates"][0]["content"]["parts"][0]["text"])


def _deterministic_verdict(best: dict[str, Any] | None) -> InvestigatorVerdict:
    if best is None:
        return InvestigatorVerdict(
            action="ESCALATE", matched_receipt_id=None, confidence=0.35,
            rationale="No unmatched callback receipts are on file for this currency; escalate to telco ops and await statement confirmation.",
            evidence=["candidate_receipts=0", f"threshold={MATCH_THRESHOLD}"],
        )
    if best["score"] >= MATCH_THRESHOLD and best["currency_ok"]:
        return InvestigatorVerdict(
            action="MATCH", matched_receipt_id=best["receipt_id"], confidence=float(best["score"]),
            rationale=(
                f"Best candidate {best['receipt_ref']} scores {best['score']:.3f} (>= {MATCH_THRESHOLD}): "
                f"ref similarity {best['ref_ratio']:.3f}, amount accuracy {best['amt_score']:.3f}, rail bonus {best['rail_bonus']:+.2f}."
            ),
            evidence=[
                f"ref_similarity={best['ref_ratio']:.3f}", f"amount_match={best['amt_score']:.3f}",
                f"rail={best['rail']} (bonus {best['rail_bonus']:+.2f})", f"composite_score={best['score']:.4f}",
            ],
        )
    return InvestigatorVerdict(
        action="ESCALATE", matched_receipt_id=None, confidence=round(max(0.5, 1.0 - best["score"]), 3),
        rationale=(
            f"Best candidate {best['receipt_ref']} only scores {best['score']:.3f} (< {MATCH_THRESHOLD}); "
            "not enough evidence to release suspense automatically — escalate to telco ops."
        ),
        evidence=[f"best_score={best['score']:.4f}", f"threshold={MATCH_THRESHOLD}", f"ref_similarity={best['ref_ratio']:.3f}"],
    )


async def investigate_incident(
    incident_id: str,
    *,
    auto_apply: bool = False,
    use_llm: bool = True,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Investigate one reconciliation incident. Returns verdict, candidates, and whether suspense was released."""
    t0 = time.perf_counter()
    async with SessionLocal() as session:
        inc = await session.get(Incident, incident_id)
        if inc is None:
            raise KeyError(f"Incident {incident_id} not found")
        tx = (await session.execute(select(PaymentTransaction).where(PaymentTransaction.idempotency_key == inc.idempotency_key))).scalars().first()
        if tx is None:
            raise KeyError(f"Transaction for incident {incident_id} not found")
        receipts = (await session.execute(select(ReconReceipt).where(ReconReceipt.matched.is_(False), ReconReceipt.quarantined.is_(False)))).scalars().all()
        candidates = []
        for r in receipts:
            cand = score_receipt_candidate(tx.external_ref, tx.amount, tx.rail, tx.currency, r)
            if cand["currency_ok"]:
                candidates.append(cand)
        candidates.sort(key=lambda c: c["score"], reverse=True)
        candidates = candidates[:6]
        incident_ctx = {
            "dispute_id": inc.id, "status": inc.status, "rail": tx.rail, "reference": tx.external_ref,
            "amount": tx.amount, "currency": tx.currency, "amount_usd": tx.amount_usd,
            "destination_account": tx.to_account_id, "current_fuzzy_score": inc.fuzzy_score,
            "existing_packet": json.loads(inc.dispute_packet_json or "{}"),
        }
        already_resolved = inc.status == "RECONCILED"

    best = candidates[0] if candidates else None
    mode = detect_llm_mode()
    llm_used = False
    verdict_source = "deterministic"
    fallback_reason: str | None = None
    verdict: InvestigatorVerdict

    if not already_resolved and use_llm and mode.get("llm_active"):
        try:
            raw_text = await _call_llm({"incident": incident_ctx, "candidate_receipts": candidates, "match_threshold": MATCH_THRESHOLD}, mode, transport)
            verdict = InvestigatorVerdict.model_validate(_extract_json(raw_text))
            llm_used = True
            verdict_source = f"llm:{mode['provider']}:{mode['model']}"
        except Exception as exc:
            fallback_reason = f"{type(exc).__name__}: {str(exc)[:140]}"
            verdict = _deterministic_verdict(best)
    else:
        verdict = _deterministic_verdict(best)

    planner_mode = verdict_source if llm_used else ("deterministic_investigator" if not mode.get("llm_active") else "deterministic_investigator:llm_fallback")

    # Safety gate: automatic release requires deterministic agreement with the verdict.
    apply_ok = bool(
        not already_resolved and best is not None and verdict.action == "MATCH"
        and verdict.matched_receipt_id == best["receipt_id"] and best["score"] >= MATCH_THRESHOLD and best["currency_ok"]
    )
    applied = False
    apply_reason = ""
    journal_entries: list[dict[str, Any]] = []
    if already_resolved:
        apply_reason = "Incident already reconciled."
    elif verdict.action != "MATCH":
        apply_reason = f"Verdict is {verdict.action}; suspense remains held pending telco confirmation."
    elif not apply_ok:
        apply_reason = "LLM recommendation not confirmed by deterministic matcher (score/receipt mismatch); kept in suspense."
    elif not auto_apply:
        apply_reason = "Auto-apply not requested; verdict stored as advisory."
    else:
        async with ledger_write_lock:
            async with SessionLocal() as session:
                async with session.begin():
                    inc2 = await session.get(Incident, incident_id)
                    tx2 = (await session.execute(select(PaymentTransaction).where(PaymentTransaction.idempotency_key == inc2.idempotency_key))).scalars().first() if inc2 else None
                    r2 = await session.get(ReconReceipt, best["receipt_id"])
                    if inc2 is None or tx2 is None or r2 is None or inc2.status == "RECONCILED" or r2.matched or tx2.status not in ("AMBIGUOUS_TIMEOUT", "DISPUTED"):
                        apply_reason = "State changed before apply (already reconciled or receipt consumed)."
                    else:
                        created = await release_suspense_for_transaction(
                            session, tx2, inc2, r2, score=best["score"], ref_ratio=best["ref_ratio"],
                            actor="LLM_RECON_INVESTIGATOR" if llm_used else "DETERMINISTIC_INVESTIGATOR",
                        )
                        journal_entries = [journal_to_dict(e) for e in created]
                        applied = True
                        apply_reason = f"Suspense released to {tx2.to_account_id} via receipt {r2.receipt_ref} (score {best['score']:.3f})."
                        await write_audit(
                            session, severity="INFO", category="RECONCILIATION", actor="RECON_INVESTIGATOR",
                            action="INVESTIGATOR_RELEASED_SUSPENSE",
                            detail=f"Investigator verdict MATCH confirmed deterministically; released {tx2.amount:,.2f} {tx2.currency} suspense for {tx2.external_ref} to {tx2.to_account_id} using receipt {r2.receipt_ref}.",
                            metadata={"incident_id": incident_id, "verdict_source": verdict_source, "confidence": verdict.confidence, "score": best["score"]},
                            correlation_id=incident_id,
                        )
                        bus.publish("recon", {"status": "RECONCILED", "incident": dispute_to_dict(inc2)})

    investigation = {
        "incident_id": incident_id,
        "verdict": verdict.model_dump(),
        "verdict_source": verdict_source,
        "planner_mode": planner_mode,
        "llm_used": llm_used,
        "fallback_reason": fallback_reason,
        "deterministic_score": best["score"] if best else 0.0,
        "matched_receipt_id": best["receipt_id"] if (applied and best) else verdict.matched_receipt_id,
        "matched_receipt_ref": best["receipt_ref"] if best else None,
        "candidates": candidates[:4],
        "applied": applied,
        "apply_reason": apply_reason,
        "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
    }

    # Persist advisory on the incident (only for open incidents; never overwrite a resolution)
    if not already_resolved:
        async with SessionLocal() as session:
            async with session.begin():
                inc3 = await session.get(Incident, incident_id)
                if inc3 is not None and inc3.status != "RECONCILED":
                    try:
                        pkt = json.loads(inc3.dispute_packet_json or "{}")
                        if not isinstance(pkt, dict):
                            pkt = {}
                    except Exception:
                        pkt = {}
                    pkt["investigation"] = investigation
                    inc3.dispute_packet_json = json.dumps(pkt)
                    await write_audit(
                        session, severity="INFO", category="RECONCILIATION", actor="RECON_INVESTIGATOR",
                        action="RECON_INVESTIGATION_COMPLETED",
                        detail=f"Investigator verdict {verdict.action} (confidence {verdict.confidence:.2f}, source {verdict_source}) for {incident_id}: {verdict.rationale[:160]}",
                        metadata={"incident_id": incident_id, "verdict_source": verdict_source, "applied": applied},
                        correlation_id=incident_id,
                    )

    async with SessionLocal() as session:
        inc_final = await session.get(Incident, incident_id)
        investigation["incident_status"] = inc_final.status if inc_final else None
        investigation["incident"] = dispute_to_dict(inc_final) if inc_final else None
    return investigation
