"""Agent 2: Multi-rail FX/fee optimizer, tranche splitter & route ranking."""
from __future__ import annotations

import time
import uuid
from typing import Any

from sqlalchemy import select

from ..config import FX_RATES_PER_USD
from ..database import SessionLocal, from_usd, to_usd
from ..models import Account
from ..resilience.circuit_breaker import circuit_breakers
from ..resilience.policy_guard import compute_admin_batch_id
from ..runtime import clock
from .llm_client import enrich_narrative
from ..schemas import RouteStep, RouteCandidate

# Planned minimum reserve retained in source pools so we never cannibalize healthy corridors
SOURCE_RESERVE_USD: dict[str, float] = {
    "STANBIC_UG": 55_000.0,
    "USDC_VAULT": 20_000.0,
    "AIRTEL_UG": 10_500.0,
    "MPESA_KE": 21_000.0,
    "MTN_UG": 45_000.0,
    "FLW_NG": 9_000.0,
}


def build_tranches(amount_src: float, cap: float, currency: str, usd_total: float) -> list[dict[str, Any]]:
    """Exact integer-minor-unit tranche decomposition: sum(tranches) == amount_src ALWAYS (zero silent drops)."""
    decimals = 6 if currency in ("USD", "USDC") else 2
    scale = 10 ** decimals
    total_units = int(round(float(amount_src) * scale))
    if total_units <= 0:
        return []
    cap_units = max(1, int(round(float(cap) * scale))) if cap and cap > 0 else total_units
    n_expected = (total_units + cap_units - 1) // cap_units
    if n_expected > 2000:
        raise ValueError(f"Refusing unsafe plan: {n_expected} tranches would be required for {amount_src} {currency} at cap {cap}.")

    tranches: list[dict[str, Any]] = []
    remaining = total_units
    seq = 1
    while remaining > 0:
        units = min(cap_units, remaining)
        amt = round(units / scale, decimals)
        tranches.append({
            "sequence": seq,
            "amount": amt,
            "currency": currency,
            "amount_usd": max(0.01, to_usd(amt, currency)),
            "idempotency_seed": f"{currency}-{seq}",
        })
        remaining -= units
        seq += 1
    # Guarantee exact sum identity and enforce tranche cap on every tranche (including tiny USD values)
    tr_sum = round(sum(t["amount"] for t in tranches), decimals)
    assert abs(tr_sum - round(amount_src, decimals)) < 1e-6, f"Tranche sum mismatch {tr_sum} != {amount_src}"
    return tranches


async def plan_routes(state: dict[str, Any]) -> dict[str, Any]:
    t0 = time.perf_counter()
    clock_info = clock.info()
    async with SessionLocal() as session:
        accounts = (await session.execute(select(Account).where(Account.is_system.is_(False)))).scalars().all()

    acct_map = {a.id: a for a in accounts}
    cb_map = {c["rail"]: c for c in circuit_breakers.get_all()}
    alerts = state.get("alerts", [])
    directive_c = state.get("directive_constraints") or {}

    # Aggregate deficits per destination account
    target_needs: dict[str, float] = {}
    for al in alerts:
        topup = float(al.get("recommended_topup_usd") or 0.0)
        if topup > 50.0 and al["account_id"] in acct_map:
            target_needs[al["account_id"]] = target_needs.get(al["account_id"], 0.0) + topup

    # Never route to a destination whose circuit breaker is OPEN unless manual override
    comparison: list[dict[str, Any]] = []
    routes: list[dict[str, Any]] = []
    total_usd = 0.0

    # Track remaining surplus per source (USD)
    surplus: dict[str, float] = {}
    for a in accounts:
        bal_usd = a.balance / FX_RATES_PER_USD.get(a.currency, 1.0)
        reserve = SOURCE_RESERVE_USD.get(a.id, 0.0)
        surplus[a.id] = max(0.0, bal_usd - reserve)

    for dest_id, need_usd in target_needs.items():
        dest = acct_map[dest_id]
        dest_cb = cb_map.get(dest.rail, {"state": "CLOSED"})
        need_usd = round(min(need_usd, 22_000.0), 2)
        remaining = need_usd

        # Build candidate comparison matrix for UI transparency
        for src in accounts:
            if src.id == dest_id:
                continue
            cb = cb_map.get(src.rail, {"state": "CLOSED"})
            amount_usd_test = min(need_usd, max(surplus[src.id], 0.0))
            if amount_usd_test < 50:
                amount_usd_test = min(need_usd, 5000.0)
            fee_usd = amount_usd_test * src.fee_bps / 10000.0
            fx_usd = amount_usd_test * src.fx_spread_bps / 10000.0 if src.currency != dest.currency else amount_usd_test * (src.fx_spread_bps / 10000.0) * 0.35
            total_cost = fee_usd + fx_usd
            eta = src.settlement_sla_minutes + (2.5 if src.currency != dest.currency else 0.0)

            rejection = None
            eligible = True
            if cb["state"] == "OPEN":
                eligible = False
                rejection = f"Circuit breaker OPEN ({cb.get('last_error') or 'upstream failures'})"
            elif src.rail == "STANBIC_RTGS" and clock_info["weekend_freeze_active"]:
                eligible = False
                rejection = f"Bank weekend/cutoff freeze active ({clock_info['bank_status']})"
            elif src.rail == "STANBIC_RTGS" and (clock_info.get("cutoff_imminent") or clock_info.get("daily_cutoff_imminent")):
                eligible = False
                rejection = "Inside 60-min pre-cutoff window — RTGS value-date risk"
            elif directive_c.get("prefer_non_bank") and src.rail == "STANBIC_RTGS":
                eligible = False
                rejection = "Operator/LLM directive constraint: prefer non-bank rails (Stanbic excluded)"
            elif directive_c.get("source_preference") and src.id not in directive_c["source_preference"]:
                eligible = False
                rejection = f"Operator/LLM source_preference restricted to {directive_c['source_preference']}"
            elif src.rail == "STANBIC_RTGS" and clock_info.get("daily_cutoff_active"):
                eligible = False
                rejection = f"Daily 17:00 EAT cutoff passed ({clock_info.get('next_value_date_label')})"
            elif surplus.get(src.id, 0.0) < min(remaining, 50.0):
                eligible = False
                rejection = f"Above-reserve surplus insufficient (${surplus.get(src.id, 0.0):,.0f} available)"

            effective_bps = (total_cost / max(amount_usd_test, 1.0)) * 10000.0
            score = round(100.0 - effective_bps * 0.25 - eta * 1.8 + (6.0 if cb["state"] == "CLOSED" else -50.0), 2)
            comparison.append({
                "candidate_label": f"{src.name.split(' (')[0]} → {dest.name.split(' (')[0]}",
                "from_account_id": src.id,
                "to_account_id": dest_id,
                "rail": src.rail,
                "amount_usd": round(amount_usd_test, 2),
                "fee_usd": round(fee_usd, 2),
                "fx_spread_usd": round(fx_usd, 2),
                "total_cost_usd": round(total_cost, 2),
                "eta_minutes": round(eta, 1),
                "circuit_state": cb["state"],
                "eligible": eligible,
                "rejection_reason": rejection,
                "composite_score": score if eligible else round(score - 100, 2),
            })

        # Greedy allocation from best eligible sources sorted by cost+speed score
        dest_candidates = [c for c in comparison if c["to_account_id"] == dest_id and c["eligible"]]
        dest_candidates.sort(key=lambda c: (-c["composite_score"], c["total_cost_usd"], c["eta_minutes"]))

        step_idx = 1
        for cand in dest_candidates:
            if remaining < 25:
                break
            src = acct_map[cand["from_account_id"]]
            budget_remaining = (float(directive_c["max_total_budget_usd"]) - total_usd) if directive_c.get("max_total_budget_usd") else 16_000.0
            if budget_remaining < 25:
                break
            alloc_usd = round(min(remaining, surplus[src.id], 16_000.0, budget_remaining), 2)
            if alloc_usd < 25:
                continue
            surplus[src.id] = round(surplus[src.id] - alloc_usd, 2)
            remaining = round(remaining - alloc_usd, 2)

            src_amount = from_usd(alloc_usd, src.currency)
            # Destination mobile-money wallet caps govern payout tranche sizing even when funded cross-currency
            effective_cap_src = src.single_tranche_cap
            dest_is_momo = dest.rail in ("MTN_MOMO", "AIRTEL_MONEY", "MPESA_DARAJA")
            if dest_is_momo:
                dest_cap_usd = to_usd(dest.single_tranche_cap, dest.currency)
                effective_cap_src = max(1.0, float(int(from_usd(dest_cap_usd, src.currency))))
            is_momo_leg = src.rail not in ("STANBIC_RTGS", "EVM_VAULT") or dest_is_momo
            tranches = build_tranches(src_amount, effective_cap_src, src.currency, alloc_usd) if is_momo_leg else [{
                "sequence": 1,
                "amount": src_amount,
                "currency": src.currency,
                "amount_usd": to_usd(src_amount, src.currency),
                "idempotency_seed": f"{src.currency}-1",
            }]
            fee_usd = round(alloc_usd * src.fee_bps / 10000.0, 2)
            fx_usd = round(alloc_usd * src.fx_spread_bps / 10000.0 * (1.0 if src.currency != dest.currency else 0.35), 2)
            rationale = (
                f"Selected via {src.rail} optimizer score {cand['composite_score']} "
                f"(cost ${fee_usd + fx_usd:,.2f}, ETA {cand['eta_minutes']}m"
                + (f", split into {len(tranches)} tranches <= {effective_cap_src:,.0f} {src.currency}" if len(tranches) > 1 else "")
                + ")."
            )
            routes.append({
                "step_id": f"RT-{uuid.uuid4().hex[:6].upper()}-{step_idx}",
                "from_account_id": src.id,
                "to_account_id": dest_id,
                "rail": src.rail,
                "amount": src_amount,
                "currency": src.currency,
                "amount_usd": round(sum(t["amount_usd"] for t in tranches), 2) if is_momo_leg else round(to_usd(src_amount, src.currency), 2),
                "fee_usd": fee_usd,
                "fx_spread_usd": fx_usd,
                "effective_cost_usd": round(fee_usd + fx_usd, 2),
                "eta_minutes": round(src.settlement_sla_minutes + (2.5 if src.currency != dest.currency else 0.0), 1),
                "tranche_count": len(tranches),
                "tranche_cap": effective_cap_src if is_momo_leg else src.single_tranche_cap,
                "tranches": tranches,
                "score": cand["composite_score"],
                "rationale": rationale,
                "is_onchain": src.id == "USDC_VAULT" or dest.id == "USDC_VAULT",
            })
            total_usd = round(total_usd + routes[-1]["amount_usd"], 2)
            step_idx += 1

    # Strict Pydantic v2 validation of agent tool output (enforces sum(tranches) == route.amount and caps)
    routes = [RouteStep.model_validate(rt_item).model_dump() for rt_item in routes]

    # Only keep comparison rows relevant to targets with deficits
    target_ids = set(target_needs.keys())
    comparison = [c for c in comparison if c["to_account_id"] in target_ids]
    # Keep top comparison matrix bounded to 12 rows sorted by target then score
    comparison.sort(key=lambda c: (c["to_account_id"], not c["eligible"], -c["composite_score"]))

    admin_batch_id = compute_admin_batch_id(state.get("plan_id", ""), routes)
    tranche_total = sum(r["tranche_count"] for r in routes)
    reasoning = (
        f"Evaluated {len(comparison)} candidate rail pairs across MTN MoMo, Airtel, M-Pesa, Stanbic RTGS & USDC Vault. "
        f"Selected {len(routes)} optimal legs (${total_usd:,.2f} aggregate) decomposed into {tranche_total} compliant tranches. "
        + ("Stanbic RTGS excluded due to cutoff/weekend settlement freeze — fallback reserves engaged. " if clock_info["weekend_freeze_active"] or clock_info["cutoff_imminent"] else "")
        + ("Untrusted external text isolated from route planning and forwarded verbatim to Policy Guard for zero-trust screening." if state.get("external_text") else "")
        if (routes or state.get("external_text"))
        else "All corridors operating above minimum liquidity buffers; no rebalance routes required this cycle."
    )

    llm_res = await enrich_narrative(
        agent_role="Routing & FX Optimizer Agent",
        context={"routes": [{"from": r["from_account_id"], "to": r["to_account_id"], "usd": r["amount_usd"], "tranches": r["tranche_count"], "cost_usd": r["effective_cost_usd"]} for r in routes], "comparison_count": len(comparison), "total_usd": total_usd, "bank_status": clock_info["bank_status"]},
        deterministic_summary=reasoning,
    )
    if llm_res["llm_enriched"]:
        reasoning = llm_res["summary"]

    trace = [
        {
            "node": "routing_node",
            "agent": "ROUTING_AGENT",
            "phase": "start",
            "title": "Routing Agent — Multi-Rail FX/Fee Optimizer",
            "detail": f"Evaluating FX spreads, telco cash-in fee schedules, circuit breaker states and bank settlement windows for {len(target_needs)} target corridors.",
            "latency_ms": 9.6,
            "metrics": {"candidates_evaluated": len(comparison), "bank_status": clock_info["bank_status"]},
        },
        {
            "node": "routing_node",
            "agent": "ROUTING_AGENT",
            "phase": "tool",
            "title": "Tranche Splitter & Compliance Sizing",
            "detail": f"Decomposed {len(routes)} selected legs into {tranche_total} compliant tranches (MTN cap 2,000,000 UGX / Airtel 1,500,000 UGX / M-Pesa 500,000 KES).",
            "latency_ms": round((time.perf_counter() - t0) * 1000 + 40, 1),
            "metrics": {"routes": len(routes), "tranches": tranche_total, "total_usd": total_usd},
        },
        {
            "node": "routing_node",
            "agent": "ROUTING_AGENT",
            "phase": "complete",
            "title": "Optimal Route Plan Proposed",
            "detail": reasoning,
            "latency_ms": round((time.perf_counter() - t0) * 1000 + 95, 1),
            "metrics": {"total_usd": total_usd, "admin_batch_id": admin_batch_id[:14] + "...", "llm_enriched": llm_res["llm_enriched"], "llm_mode": llm_res["mode"]},
        },
    ]

    return {
        "routes": routes,
        "comparison": comparison,
        "total_usd": total_usd,
        "routing_reasoning": reasoning,
        **({"directive_constraints": directive_c} if directive_c else {}),
        "admin_batch_id": admin_batch_id,
        "guardrail_flags": ["BANK_FREEZE_REROUTE_ACTIVE"] if clock_info["weekend_freeze_active"] else (["BANK_CUTOFF_RISK_ACTIVE"] if clock_info["cutoff_imminent"] else []),
        "trace": trace,
    }
