"""Deterministic execution engine: SHA-256 idempotency, rail adapters, chain-verified settlement & double-entry posting.

Invariant: ledger 'SETTLED' is NEVER recorded before and independently of rail confirmation. For on-chain USDC Vault legs,
real vault attemptRebalance must confirm on-chain (receipt status == 1 AND matching LiquidityRebalanced event amount) before
tranches are posted SETTLED or moved to SUSPENSE. NO owner private key is ever used by this module to unlock batches.
"""
from __future__ import annotations

import asyncio
import hashlib
import secrets
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select

from ..adapters.base import PaymentRailAdapter
from ..adapters.banking_rails import FlutterwaveNgnAdapter, StanbicRtgAdapter
from ..adapters.mobile_money import AirtelMoneyAdapter, MTNMomoAdapter, MpesaDarajaAdapter
from ..adapters.web3_vault import web3_bridge
from ..database import SessionLocal, from_usd, ledger_write_lock, post_journal_group, to_usd, write_audit
from ..models import Account, Incident, PaymentTransaction, ReconReceipt
from ..resilience.circuit_breaker import circuit_breakers
from ..resilience.idempotency import idempotency_store, make_idempotency_key
from ..runtime import bus
from ..serializers import account_to_dict, journal_to_dict

ADAPTERS: dict[str, PaymentRailAdapter] = {
    "MTN_MOMO": MTNMomoAdapter(),
    "AIRTEL_MONEY": AirtelMoneyAdapter(),
    "MPESA_DARAJA": MpesaDarajaAdapter(),
    "STANBIC_RTGS": StanbicRtgAdapter(),
    "FLUTTERWAVE_NG": FlutterwaveNgnAdapter(),
}


async def execute_routes(state: dict[str, Any]) -> dict[str, Any]:
    t0 = time.perf_counter()
    plan_id = state.get("plan_id", f"PLAN-{uuid.uuid4().hex[:8].upper()}")
    routes = state.get("routes", [])
    admin_batch_id = state.get("admin_batch_id", "")

    results: list[dict[str, Any]] = []
    total_settled_usd = 0.0
    total_timeout_usd = 0.0
    total_failed_usd = 0.0
    duplicate_blocks = 0
    onchain_hashes: list[str] = []
    onchain_transfers: list[dict[str, Any]] = []
    new_entries_payload: list[dict[str, Any]] = []
    step_usd_settled = 0.0
    step_settled = 0
    step_timeout = 0
    step_failed = 0
    step_timeout_usd = 0.0
    step_failed_usd = 0.0

    for route in routes:
        step_id = route["step_id"]
        from_id = route["from_account_id"]
        to_id = route["to_account_id"]
        rail = route["rail"]

        async with SessionLocal() as session:
            from_acct = await session.get(Account, from_id)
            to_acct = await session.get(Account, to_id)
            if not from_acct or not to_acct:
                continue
            from_cur = from_acct.currency
            to_cur = to_acct.currency
            from_fee_bps = from_acct.fee_bps
            dest_corridor = to_acct.corridor
            dest_rail = to_acct.rail

        tranche_jobs: list[tuple[dict[str, Any], str, str, float, float]] = []
        for tr in route.get("tranches", []):
            seq = tr["sequence"]
            amount_src = round(float(tr["amount"]), 6)
            amount_dst = from_usd(to_usd(amount_src, from_cur), to_cur)
            idem_key = make_idempotency_key("LP-IDEM-v1", plan_id, step_id, seq, from_id, to_id, f"{amount_src:.6f}", from_cur)
            reference = f"{rail[:3]}-{secrets.token_hex(3).upper()}"
            acquired = await idempotency_store.acquire(idem_key, {"plan_id": plan_id, "reference": reference})
            if acquired:
                tranche_jobs.append((tr, idem_key, reference, amount_src, amount_dst))
            else:
                duplicate_blocks += 1
                results.append({
                    "step_id": step_id, "sequence": seq, "status": "DUPLICATE_BLOCKED",
                    "idempotency_key": idem_key, "amount": amount_src, "currency": from_cur,
                    "message": "SHA-256 idempotency lock already held — duplicate spend prevented.",
                })

        # Pre-check persistent DB unique constraint for replays
        async def _dispatch(job):
            tr, idem_key, reference, amount_src, amount_dst = job
            async with SessionLocal() as s:
                existing = (await s.execute(select(PaymentTransaction).where(PaymentTransaction.idempotency_key == idem_key))).scalars().first()
            if existing:
                await idempotency_store.complete(idem_key, {"status": existing.status, "reference": existing.external_ref})
                return (job, {"status": "DUPLICATE_BLOCKED", "external_ref": existing.external_ref, "latency_ms": 0.0, "message": "Persistent ledger idempotency constraint blocked replay.", "fee_amount": 0.0}, False)

            if not circuit_breakers.begin_request(rail):
                await idempotency_store.release(idem_key)
                return (job, {"status": "FAILED", "external_ref": reference, "latency_ms": 0.0, "message": f"Circuit breaker OPEN (or half-open probe slots full) on {rail} — fail-fast protected.", "fee_amount": 0.0}, False)

            adapter = ADAPTERS.get(rail)
            try:
                res = await adapter.transfer(
                    from_account_id=from_id, to_account_id=to_id, amount=amount_src, currency=from_cur,
                    reference=reference, metadata={"fee_bps": from_fee_bps, "plan_id": plan_id, "dest_rail": dest_rail, "msisdn": to_acct.msisdn},
                )
                out = {"status": res.status, "external_ref": res.external_ref, "latency_ms": res.latency_ms, "fee_amount": res.fee_amount, "message": res.message}
                if res.status == "FAILED":
                    circuit_breakers.record_failure(rail, "ADAPTER_REPORTED_FAILED", res.latency_ms)
                return (job, out, True)
            except Exception as exc:
                circuit_breakers.record_failure(rail, f"ADAPTER_EXCEPTION_{type(exc).__name__}", 0.0)
                return (job, {"status": "FAILED", "external_ref": reference, "latency_ms": 0.0, "message": f"{type(exc).__name__}: {exc}", "fee_amount": 0.0}, False)

        onchain_leg_tx = None
        onchain_leg_onchain = False
        onchain_leg_msg = ""

        if rail == "EVM_VAULT":
            # Settle USDC on-chain FIRST for exact tranche sum — no fake pre-settlement, no 25k cap mismatch, no owner auto-approval
            if not circuit_breakers.can_execute("EVM_VAULT"):
                dispatched = [(j, {"status": "FAILED", "external_ref": j[2], "latency_ms": 0.0, "fee_amount": 0.0, "message": "EVM_VAULT circuit breaker OPEN."}, False) for j in tranche_jobs]
            else:
                exact_leg_usd = round(sum(to_usd(j[3], from_cur) for j in tranche_jobs), 6)
                on_start = time.perf_counter()
                try:
                    oc = await web3_bridge.rebalance_onchain(
                        batch_id=hashlib.sha256(f"{plan_id}:{step_id}".encode()).hexdigest()[:64],
                        from_rail="ONCHAIN_USDC_VAULT",
                        from_corridor="USDC_VAULT",
                        to_corridor=dest_corridor,
                        to_corridor_code=dest_corridor,
                        amount_usd=exact_leg_usd,
                        admin_batch_id_hex=admin_batch_id or ("0x" + "00" * 32),
                        idempotency_hash_hex=hashlib.sha256(f"onchain:{plan_id}:{step_id}".encode()).hexdigest(),
                    )
                except Exception as exc:
                    oc = {"status": "BLOCKED_ONCHAIN", "on_chain": False, "message": f"EVM bridge exception: {type(exc).__name__}: {exc}"}

                on_lat_ms = (time.perf_counter() - on_start) * 1000
                oc_lat = float(oc.get("block_number") is not None) * 0 + max(80.0, on_lat_ms)
                if oc.get("status") == "SETTLED":
                    circuit_breakers.record_success("EVM_VAULT", oc_lat)
                    onchain_leg_tx = oc.get("tx_hash")
                    onchain_leg_onchain = bool(oc.get("on_chain", False))
                    onchain_leg_msg = oc.get("message", "")
                    if onchain_leg_tx:
                        onchain_hashes.append(onchain_leg_tx)
                    onchain_transfers.append({
                        "step_id": step_id, "tx_hash": onchain_leg_tx, "amount_usd": round(exact_leg_usd, 2),
                        "on_chain": onchain_leg_onchain, "destination": oc.get("destination"), "corridor": dest_corridor,
                    })

                    from ..runtime import chaos as _chaos
                    telco_chaos_hit = bool(dest_rail in _chaos.telco_timeout_rails)
                    if telco_chaos_hit:
                        circuit_breakers.record_failure(dest_rail, "OFFRAMP_TELCO_CONFIRMATION_TIMEOUT", oc_lat)
                        out_items = [
                            (j, {"status": "AMBIGUOUS_TIMEOUT", "external_ref": j[2], "latency_ms": round(oc_lat, 1), "fee_amount": 0.0,
                                 "message": f"On-chain USDC vault settled {exact_leg_usd:,.2f} USDC (tx {str(onchain_leg_tx)[:16]}…), but off-ramp payout into {dest_rail} timed out awaiting telco callback; held in USDC suspense."}, True)
                            for j in tranche_jobs
                        ]
                    else:
                        out_items = [
                            (j, {"status": "SETTLED", "external_ref": j[2], "latency_ms": round(oc_lat, 1),
                                 "fee_amount": round(j[3] * from_fee_bps / 10000.0, 4),
                                 "message": f"On-chain vault transfer confirmed to corridor custody {str(oc.get('destination', ''))[:10]}… — {onchain_leg_msg}"}, True)
                            for j in tranche_jobs
                        ]
                    dispatched = out_items
                else:
                    circuit_breakers.record_failure("EVM_VAULT", "ONCHAIN_SWEEP_BLOCKED_OR_FAILED", oc_lat)
                    dispatched = [
                        (j, {"status": "FAILED", "external_ref": j[2], "latency_ms": round(oc_lat, 1), "fee_amount": 0.0,
                             "message": f"On-chain vault sweep NOT settled — no funds moved on ledger. {oc.get('message', '')}"}, False)
                        for j in tranche_jobs
                    ]
        else:
            dispatched = await asyncio.gather(*[_dispatch(j) for j in tranche_jobs]) if tranche_jobs else []

        # Persist paired double-entry journals + PaymentTransaction rows atomically per route leg
        async with ledger_write_lock:
            async with SessionLocal() as session:
                async with session.begin():
                    j_legs: list[dict[str, Any]] = []
                    step_settled = 0
                    step_timeout = 0
                    step_failed = 0
                    step_usd_settled = 0.0
                    step_timeout_usd = 0.0
                    step_failed_usd = 0.0

                    for (tr, idem_key, reference, amount_src, amount_dst), out, did_call in dispatched:
                        status = out["status"]
                        usd_val = round(to_usd(amount_src, from_cur), 2)

                        if status == "SETTLED":
                            step_settled += 1
                            step_usd_settled = round(step_usd_settled + usd_val, 2)
                            if from_cur == to_cur:
                                j_legs.extend([
                                    {"account_id": from_id, "direction": "DEBIT", "amount": amount_src, "currency": from_cur, "counterparty_account_id": to_id},
                                    {"account_id": to_id, "direction": "CREDIT", "amount": amount_dst, "currency": to_cur, "counterparty_account_id": from_id},
                                ])
                            else:
                                j_legs.extend([
                                    {"account_id": from_id, "direction": "DEBIT", "amount": amount_src, "currency": from_cur, "counterparty_account_id": f"FX_{from_cur}"},
                                    {"account_id": f"FX_{from_cur}", "direction": "CREDIT", "amount": amount_src, "currency": from_cur, "counterparty_account_id": from_id},
                                    {"account_id": f"FX_{to_cur}", "direction": "DEBIT", "amount": amount_dst, "currency": to_cur, "counterparty_account_id": to_id},
                                    {"account_id": to_id, "direction": "CREDIT", "amount": amount_dst, "currency": to_cur, "counterparty_account_id": f"FX_{to_cur}"},
                                ])
                            tx_row = PaymentTransaction(
                                idempotency_key=idem_key, plan_id=plan_id, batch_id=step_id,
                                from_account_id=from_id, to_account_id=to_id, amount=amount_src, currency=from_cur,
                                amount_usd=usd_val, fee_amount=out.get("fee_amount", 0.0), rail=rail,
                                status="SETTLED", external_ref=reference, tx_hash=onchain_leg_tx,
                                on_chain=bool(onchain_leg_tx and onchain_leg_onchain), latency_ms=out.get("latency_ms", 0.0), note=out.get("message", ""),
                            )
                            session.add(tx_row)
                            await idempotency_store.complete(idem_key, {"status": "SETTLED", "reference": reference})

                        elif status == "AMBIGUOUS_TIMEOUT":
                            step_timeout += 1
                            step_timeout_usd = round(step_timeout_usd + usd_val, 2)
                            j_legs.extend([
                                {"account_id": from_id, "direction": "DEBIT", "amount": amount_src, "currency": from_cur, "counterparty_account_id": f"SUSPENSE_{from_cur}"},
                                {"account_id": f"SUSPENSE_{from_cur}", "direction": "CREDIT", "amount": amount_src, "currency": from_cur, "counterparty_account_id": from_id},
                            ])
                            tx_row = PaymentTransaction(
                                idempotency_key=idem_key, plan_id=plan_id, batch_id=step_id,
                                from_account_id=from_id, to_account_id=to_id, amount=amount_src, currency=from_cur,
                                amount_usd=usd_val, fee_amount=0.0, rail=rail,
                                status="AMBIGUOUS_TIMEOUT", external_ref=reference, tx_hash=onchain_leg_tx,
                                on_chain=bool(onchain_leg_tx and onchain_leg_onchain), latency_ms=out.get("latency_ms", 0.0), note=out.get("message", ""),
                            )
                            session.add(tx_row)
                            await idempotency_store.complete(idem_key, {"status": "AMBIGUOUS_TIMEOUT", "reference": reference})

                            incident_id = f"DSP-{datetime.now().year}-{uuid.uuid4().hex[:6].upper()}"
                            session.add(Incident(
                                id=incident_id, transaction_ref=reference, idempotency_key=idem_key,
                                rail=rail, account_id=to_id, amount=amount_src, currency=from_cur,
                                status="AMBIGUOUS_TIMEOUT", fuzzy_score=0.0, dispute_packet_json="{}",
                            ))
                            if tr["sequence"] % 4 != 0:
                                perturbed = reference[:-1] + ("X" if reference[-1] != "X" else "Z")
                                session.add(ReconReceipt(
                                    receipt_ref=perturbed, expected_ref=reference, rail=rail,
                                    amount=amount_src, currency=from_cur,
                                    raw_text=f"USSD CALLBACK: Ref {perturbed} Amount {amount_src:,.0f} {from_cur} Confirmed ID {perturbed}",
                                    source="USSD_SIM", matched=False, quarantined=False,
                                ))

                        else:  # FAILED, REJECTED_FROZEN, DUPLICATE_BLOCKED
                            if status == "DUPLICATE_BLOCKED":
                                step_failed += 1
                            else:
                                step_failed += 1
                                step_failed_usd = round(step_failed_usd + usd_val, 2)
                                await idempotency_store.release(idem_key)
                            dup_suffix = f":dup:{seq}:{reference}" if status == "DUPLICATE_BLOCKED" else ""
                            session.add(PaymentTransaction(
                                idempotency_key=idem_key + dup_suffix if dup_suffix else idem_key, plan_id=plan_id, batch_id=step_id,
                                from_account_id=from_id, to_account_id=to_id, amount=amount_src, currency=from_cur,
                                amount_usd=usd_val, fee_amount=0.0, rail=rail, status=status if status != "DUPLICATE_BLOCKED" else "BLOCKED_DUPLICATE",
                                external_ref=reference, on_chain=False, latency_ms=out.get("latency_ms", 0.0), note=out.get("message", ""),
                            ))

                        results.append({
                            "step_id": step_id, "sequence": tr["sequence"], "status": status,
                            "reference": reference, "idempotency_key": idem_key,
                            "amount": amount_src, "currency": from_cur, "amount_usd": usd_val,
                            "latency_ms": out.get("latency_ms", 0.0), "message": out.get("message", ""),
                        })

                    created_j = []
                    if j_legs:
                        created_j = await post_journal_group(
                            session, j_legs,
                            idempotency_key=make_idempotency_key("JRN-GROUP", plan_id, step_id),
                            reference=f"{plan_id[:14]}-{step_id[-4:]}", memo=f"Rebalance {from_id} -> {to_id} ({route.get('tranche_count', 1)} tranche batch){' [EVM on-chain anchored]' if onchain_leg_tx else ''}",
                            plan_id=plan_id, status="POSTED",
                        )
                        new_entries_payload.extend([journal_to_dict(e) for e in created_j])

                    await write_audit(
                        session, severity="WARN" if step_timeout or step_failed else "INFO",
                        category="EXECUTION", actor="EXECUTION_NODE", action="ROUTE_LEG_EXECUTED",
                        detail=f"{step_id} ({from_id} → {to_id}): {step_settled} settled, {step_timeout} timeout/suspense, {step_failed} failed. USD ${step_usd_settled:,.2f} settled.",
                        metadata={"plan_id": plan_id, "step_id": step_id, "onchain_tx": onchain_leg_tx, "step_usd_settled": step_usd_settled},
                        correlation_id=state.get("cycle_id", plan_id),
                    )

        total_settled_usd = round(total_settled_usd + step_usd_settled, 2)
        total_timeout_usd = round(total_timeout_usd + step_timeout_usd, 2)
        total_failed_usd = round(total_failed_usd + step_failed_usd, 2)

    async with SessionLocal() as session:
        accts = (await session.execute(select(Account).where(Account.is_system.is_(False)))).scalars().all()
    cb_map = {c["rail"]: c["state"] for c in circuit_breakers.get_all()}
    bus.publish("balances", {"accounts": [account_to_dict(a, cb_map.get(a.rail, "CLOSED")) for a in accts]})
    if new_entries_payload:
        bus.publish("ledger", {"entries": new_entries_payload[-40:]})

    latency_total = round((time.perf_counter() - t0) * 1000, 1)
    planned_total_usd = round(sum(float(r.get("amount_usd", 0.0)) for r in routes), 2)
    accounted_usd = round(total_settled_usd + total_timeout_usd, 2)
    summary = {
        "planned_total_usd": planned_total_usd,
        "settled_usd": round(total_settled_usd, 2),
        "timeout_usd": round(total_timeout_usd, 2),
        "failed_usd": round(total_failed_usd, 2),
        "accounted_usd": accounted_usd,
        "all_planned_funds_accounted": abs(accounted_usd - planned_total_usd) < 0.05 and planned_total_usd > 0,
        "duplicate_blocks": duplicate_blocks,
        "onchain_tx_hashes": onchain_hashes,
        "onchain_transfers": onchain_transfers,
        "onchain_transferred_usd": round(sum(t["amount_usd"] for t in onchain_transfers), 2),
        "latency_ms": latency_total,
        "executions": len(results),
    }

    trace = [
        {
            "node": "execution_node", "agent": "EXECUTION_NODE", "phase": "tool",
            "title": "SHA-256 Idempotency Locks & Rail Adapters Dispatched",
            "detail": f"Acquired {len(results) - duplicate_blocks} deterministic SHA-256 locks; executed {len(results)} tranche calls across rail adapters. Duplicate replays blocked: {duplicate_blocks}.",
            "latency_ms": latency_total * 0.6,
            "metrics": {"locks_acquired": len(results) - duplicate_blocks, "duplicate_blocks": duplicate_blocks},
        },
        {
            "node": "execution_node", "agent": "EXECUTION_NODE", "phase": "complete",
            "title": "Chain-Verified Double-Entry Journals Committed",
            "detail": (
                f"Posted balanced DEBIT/CREDIT journals ONLY for confirmed settlements (plus suspense for confirmed timeout outflows). "
                f"Settled ${total_settled_usd:,.2f}, suspense ${total_timeout_usd:,.2f}, unexecuted/failed ${total_failed_usd:,.2f} (planned ${planned_total_usd:,.2f})."
                + (f" On-chain vault sweeps confirmed ({len(onchain_hashes)} txs)." if onchain_hashes else "")
            ),
            "latency_ms": latency_total, "metrics": summary,
        },
    ]
    if onchain_hashes:
        trace.insert(1, {
            "node": "execution_node", "agent": "EXECUTION_NODE", "phase": "tool",
            "title": "LedgerPulseTreasuryVault.sol · ECDSA-Authorized On-Chain Sweep",
            "detail": f"Executed attemptRebalance on EVM — tx {onchain_hashes[0][:18]}... ({len(onchain_hashes)} confirmed transactions, payouts to owner-registered corridor custody wallets).",
            "latency_ms": latency_total * 0.5, "metrics": {"tx_hashes": onchain_hashes, "onchain_transfers": onchain_transfers},
        })

    return {"execution_results": results, "execution_summary": summary, "trace": trace}
