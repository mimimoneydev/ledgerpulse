"""Agent 1: Burn-rate forecasting, Friday bank cutoff & telco SLA scoring."""
from __future__ import annotations

import time
import uuid
from typing import Any

from sqlalchemy import select

from ..config import FX_RATES_PER_USD
from ..database import SessionLocal, to_usd
from ..models import Account
from ..resilience.circuit_breaker import circuit_breakers
from ..runtime import chaos, clock
from .llm_client import enrich_narrative
from ..schemas import LiquidityAlert
from .forecast_model import compute_ledger_burn_forecast
from .fx_service import get_fx_snapshot

# Baseline 24h outflow in USD per rail under normal business conditions
BASELINE_24H_OUTFLOW_USD: dict[str, float] = {
    "MTN_UG": 46_000.0,
    "AIRTEL_UG": 3_200.0,
    "MPESA_KE": 9_500.0,
    "STANBIC_UG": 22_000.0,
    "USDC_VAULT": 15_000.0,
    "FLW_NG": 4_000.0,
}

# Minimum target operating float (USD) and minimum reserve floor retained for funding pools
TARGET_BUFFER_USD: dict[str, float] = {
    "MTN_UG": 56_000.0,
    "AIRTEL_UG": 12_000.0,
    "MPESA_KE": 30_000.0,
    "FLW_NG": 12_000.0,
}

MIN_SOURCE_RESERVE_USD: dict[str, float] = {
    "STANBIC_UG": 60_000.0,
    "USDC_VAULT": 25_000.0,
    "AIRTEL_UG": 10_000.0,
    "MPESA_KE": 22_000.0,
    "MTN_UG": 45_000.0,
    "FLW_NG": 8_000.0,
}


def _surge_multiplier(account_id: str) -> float:
    if not chaos.payout_surge_active:
        return 1.0
    if account_id == "MTN_UG":
        return 3.85  # merchant payday + mobile voucher surge on MTN
    if account_id == "AIRTEL_UG":
        return 2.1
    if account_id == "MPESA_KE":
        return 1.75
    return 1.2


async def analyze_forecast(state: dict[str, Any]) -> dict[str, Any]:
    t0 = time.perf_counter()
    clock_info = clock.info()
    async with SessionLocal() as session:
        accounts = (await session.execute(select(Account).where(Account.is_system.is_(False)))).scalars().all()

    cb_map = {c["rail"]: c for c in circuit_breakers.get_all()}
    model_fc = await compute_ledger_burn_forecast()
    fx_snap = await get_fx_snapshot()
    model_accts = model_fc.get("accounts", {})
    alerts: list[dict[str, Any]] = []

    # Explicit operator target override takes priority when requested
    if state.get("target_account_id") and state.get("amount_usd"):
        acct = next((a for a in accounts if a.id == state["target_account_id"]), None)
        if acct:
            alerts.append({
                "alert_id": f"ALR-{uuid.uuid4().hex[:6].upper()}",
                "severity": "HIGH",
                "account_id": acct.id,
                "rail": acct.rail,
                "currency": acct.currency,
                "balance": acct.balance,
                "balance_usd": to_usd(acct.balance, acct.currency),
                "projected_24h_outflow_usd": round(BASELINE_24H_OUTFLOW_USD.get(acct.id, 5000.0) * _surge_multiplier(acct.id), 2),
                "runway_hours": round((acct.balance / FX_RATES_PER_USD[acct.currency]) / max(BASELINE_24H_OUTFLOW_USD.get(acct.id, 5000.0) * _surge_multiplier(acct.id), 1.0) * 24, 1),
                "reason_code": "MANUAL_TREASURY_DIRECTIVE",
                "message": f"Operator-directed top-up of ${state['amount_usd']:,.2f} USD equivalent requested for {acct.name}.",
                "recommended_topup_usd": float(state["amount_usd"]),
            })

    manual_directive = bool(state.get('target_account_id'))
    for a in accounts:
        rate = FX_RATES_PER_USD.get(a.currency, 1.0)
        bal_usd = a.balance / rate
        mult = _surge_multiplier(a.id)
        outflow_usd = model_accts.get(a.id, {}).get("projected_24h_usd", BASELINE_24H_OUTFLOW_USD.get(a.id, 5_000.0)) * mult
        runway_h = round(bal_usd / max(outflow_usd, 1.0) * 24.0, 1)
        cb = cb_map.get(a.rail, {"state": "CLOSED"})

        if cb["state"] == "OPEN":
            alerts.append({
                "alert_id": f"ALR-{uuid.uuid4().hex[:6].upper()}",
                "severity": "HIGH",
                "account_id": a.id,
                "rail": a.rail,
                "currency": a.currency,
                "balance": round(a.balance, 2),
                "balance_usd": round(bal_usd, 2),
                "projected_24h_outflow_usd": round(outflow_usd, 2),
                "runway_hours": runway_h,
                "reason_code": "CIRCUIT_BREAKER_OPEN",
                "message": f"{a.name} rail circuit breaker is OPEN ({cb.get('last_error') or 'upstream failures'}). Re-routing liquidity via alternative rails.",
                "recommended_topup_usd": 0.0,
            })

        target_buf = TARGET_BUFFER_USD.get(a.id)
        if target_buf is not None and not manual_directive:
            effective_target = target_buf * (1.65 if chaos.payout_surge_active and a.id == "MTN_UG" else 1.0)
            # Prevent duplicate manual-target alerts from double-counting
            already = any(al["account_id"] == a.id and al["reason_code"] == "MANUAL_TREASURY_DIRECTIVE" for al in alerts)
            if not already and (bal_usd < effective_target or (runway_h < 18.0 and a.id in TARGET_BUFFER_USD)):
                deficit_usd = max(effective_target - bal_usd, outflow_usd * 0.55)
                severity = "CRITICAL" if runway_h < 10.0 or chaos.payout_surge_active and a.id == "MTN_UG" else "MEDIUM"
                reason = "PAYOUT_SURGE_BURN_ACCELERATION" if chaos.payout_surge_active else "SUB_TARGET_LIQUIDITY_BUFFER"
                alerts.append({
                    "alert_id": f"ALR-{uuid.uuid4().hex[:6].upper()}",
                    "severity": severity,
                    "account_id": a.id,
                    "rail": a.rail,
                    "currency": a.currency,
                    "balance": round(a.balance, 2),
                    "balance_usd": round(bal_usd, 2),
                    "projected_24h_outflow_usd": round(outflow_usd, 2),
                    "runway_hours": runway_h,
                    "reason_code": reason,
                    "message": (
                        f"{a.name} runway compresses to {runway_h:.1f}h at ${outflow_usd:,.0f}/24h burn "
                        f"({'3.85x merchant payout surge active' if chaos.payout_surge_active and a.id == 'MTN_UG' else 'baseline velocity'}). "
                        f"Float ${bal_usd:,.0f} vs target ${effective_target:,.0f}."
                    ),
                    "recommended_topup_usd": round(min(deficit_usd, 18_000.0), 2),
                })

    # Friday 16:30 EAT pre-weekend bank cutoff & weekend settlement freeze telemetry
    if clock_info["weekend_freeze_active"]:
        stanbic_bal = next((a for a in accounts if a.id == "STANBIC_UG"), None)
        alerts.append({
            "alert_id": f"ALR-{uuid.uuid4().hex[:6].upper()}",
            "severity": "HIGH",
            "account_id": "STANBIC_UG",
            "rail": "STANBIC_RTGS",
            "currency": "UGX",
            "balance": round(stanbic_bal.balance, 2) if stanbic_bal else 0.0,
            "balance_usd": to_usd(stanbic_bal.balance, "UGX") if stanbic_bal else 0.0,
            "projected_24h_outflow_usd": 0.0,
            "runway_hours": 999.0,
            "reason_code": "BANK_WEEKEND_FREEZE_ACTIVE",
            "message": f"Stanbic RTGS frozen ({clock_info['display']}, {clock_info['bank_status']}). Zero weekend settlement — route float via USDC Vault or pre-funded telco reserves.",
            "recommended_topup_usd": 0.0,
        })
    elif clock_info["cutoff_imminent"]:
        mins_left = max(1, int(clock_info["seconds_to_weekend_cutoff"] // 60))
        alerts.append({
            "alert_id": f"ALR-{uuid.uuid4().hex[:6].upper()}",
            "severity": "HIGH",
            "account_id": "STANBIC_UG",
            "rail": "STANBIC_RTGS",
            "currency": "UGX",
            "balance": 0.0,
            "balance_usd": 0.0,
            "projected_24h_outflow_usd": 22_000.0,
            "runway_hours": 999.0,
            "reason_code": "FRIDAY_CUTOFF_APPROACHING",
            "message": f"Simulated clock {clock_info['display']}: T-minus {mins_left} min to 17:00 EAT Friday RTGS cutoff (63h weekend freeze). Avoid new non-critical bank dependencies; pre-position telco float.",
            "recommended_topup_usd": 0.0,
        })

    alerts = [LiquidityAlert.model_validate(a).model_dump() for a in alerts]
    criticals = sum(1 for x in alerts if x["severity"] == "CRITICAL")
    highs = sum(1 for x in alerts if x["severity"] == "HIGH")
    summary = (
        f"Scanned {len(accounts)} live corridors at {clock_info['display']} ({clock_info['bank_status']}). "
        f"Detected {len(alerts)} actionable alerts ({criticals} critical, {highs} high). "
        + ("Weekend RTGS freeze active — bank settlement legs constrained. " if clock_info["weekend_freeze_active"] else "")
        + ("MTN MoMo velocity multiplier 3.85x active under merchant payout surge. " if chaos.payout_surge_active else "")
    )

    llm_res = await enrich_narrative(
        agent_role="Forecast Agent",
        context={"alerts_count": len(alerts), "top_alerts": alerts[:5], "clock": clock_info, "payout_surge": chaos.payout_surge_active},
        deterministic_summary=summary,
    )
    summary = llm_res["summary"]
    if llm_res.get("highlights"):
        summary = summary + " " + " ".join(llm_res["highlights"][:2])

    trace = [
        {
            "node": "forecast_node",
            "agent": "FORECAST_AGENT",
            "phase": "start",
            "title": "Forecast Agent — Ingesting Treasury Telemetry",
            "detail": f"Polling 24h outflow velocity models, simulated EAT clock ({clock_info['weekday']} {clock_info['display'].split(', ')[-1]}) and 6 circuit breaker registries.",
            "latency_ms": 12.4,
            "metrics": {"corridors_scanned": len(accounts), "clock": clock_info["display"]},
        },
        {
            "node": "forecast_node",
            "agent": "FORECAST_AGENT",
            "phase": "thought",
            "title": "Burn-Rate & SLA Runway Projection",
            "detail": summary,
            "latency_ms": round((time.perf_counter() - t0) * 1000 + 85, 1),
            "metrics": {"critical_alerts": criticals, "high_alerts": highs, "total_alerts": len(alerts), "llm_enriched": llm_res["llm_enriched"], "llm_mode": llm_res["mode"], "model_version": model_fc["model_version"], "fx_source": fx_snap["source"]},
        },
    ]
    for al in alerts[:4]:
        trace.append({
            "node": "forecast_node",
            "agent": "FORECAST_AGENT",
            "phase": "tool",
            "title": f"LiquidityAlert · {al['reason_code']}",
            "detail": al["message"],
            "latency_ms": 4.2,
            "metrics": {"severity": al["severity"], "account_id": al["account_id"], "recommended_topup_usd": al["recommended_topup_usd"]},
        })
    trace.append({
        "node": "forecast_node",
        "agent": "FORECAST_AGENT",
        "phase": "complete",
        "title": "Forecast Node Complete",
        "detail": f"Emitted {len(alerts)} structured LiquidityAlert objects for Routing Agent.",
        "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
        "metrics": {"alerts": len(alerts)},
    })

    return {"alerts": alerts, "forecast_summary": summary, "forecast_model_meta": {"model_version": model_fc["model_version"], "fx_source": fx_snap["source"]}, "trace": trace}
