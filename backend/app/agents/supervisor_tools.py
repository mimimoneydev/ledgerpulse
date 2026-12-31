"""Read-only tools exposed to the LLM Supervisor via native provider tool-calling.

Every tool is deterministic, side-effect free and bounded in output size so it is safe to hand
to a model. The Supervisor can ONLY observe; it cannot move funds, change policy or touch the chain.
All five tools are also invoked in a fixed order by the zero-key deterministic planner fallback.
"""
from __future__ import annotations

from typing import Any, Awaitable, Callable

from sqlalchemy import func, select

from ..adapters.web3_vault import web3_bridge
from ..database import SessionLocal, to_usd
from ..models import Account, PaymentTransaction
from ..resilience.circuit_breaker import circuit_breakers
from ..runtime import chaos, clock
from .forecast_model import compute_ledger_burn_forecast
from .fx_service import get_fx_snapshot

NO_ARGS_SCHEMA: dict[str, Any] = {"type": "object", "properties": {}, "additionalProperties": False}


async def tool_get_balances() -> dict[str, Any]:
    async with SessionLocal() as session:
        accts = (await session.execute(select(Account).where(Account.is_system.is_(False)))).scalars().all()
    rows = [{
        "id": a.id, "rail": a.rail, "currency": a.currency, "balance": round(a.balance, 2),
        "balance_usd": to_usd(a.balance, a.currency),
    } for a in accts]
    return {
        "accounts": rows,
        "total_usd": round(sum(r["balance_usd"] for r in rows), 2),
        "eligible_targets": [r["id"] for r in rows if r["id"] != "USDC_VAULT"],
        "funding_sources": [r["id"] for r in rows if r["id"] == "USDC_VAULT"],
    }


async def tool_get_fx_rates() -> dict[str, Any]:
    snap = await get_fx_snapshot()
    rates = snap.get("rates", {})
    return {
        "base": "USD",
        "rates": {k: rates.get(k) for k in ("UGX", "KES", "NGN")},
        "source": snap.get("source"),
        "cached": snap.get("cached"),
        "fetched_iso": snap.get("fetched_iso"),
    }


async def tool_get_burn_forecast() -> dict[str, Any]:
    fc = await compute_ledger_burn_forecast()
    accounts = {
        aid: {
            "projected_24h_usd": v.get("projected_24h_usd"),
            "ci_low_24h_usd": v.get("ci_low_24h_usd"),
            "ci_high_24h_usd": v.get("ci_high_24h_usd"),
            "real_tx_count": v.get("real_tx_count"),
        }
        for aid, v in fc.get("accounts", {}).items()
    }
    series = fc.get("corridor_next_12h", [])
    return {
        "model_version": fc.get("model_version"),
        "accounts": accounts,
        "corridor_total_next_12h_usd": round(sum(p.get("forecast_outflow_usd", 0.0) for p in series), 2),
        "peak_hour_forecast_usd": round(max((p.get("forecast_outflow_usd", 0.0) for p in series), default=0.0), 2),
    }


async def tool_list_rails_health() -> dict[str, Any]:
    circuits = [{
        "rail": c.get("rail"), "state": c.get("state"), "last_error": c.get("last_error"),
        "avg_latency_ms": c.get("avg_latency_ms"), "failure_count": c.get("failure_count"),
    } for c in circuit_breakers.get_all()]
    ck = clock.info()
    evm = await web3_bridge.get_vault_state()
    return {
        "rails": circuits,
        "clock": {
            "display": ck.get("display"), "daily_cutoff_active": ck.get("daily_cutoff_active"),
            "weekend_freeze_active": ck.get("weekend_freeze_active"), "bank_status": ck.get("bank_status"),
        },
        "evm": {"connected": evm.get("connected"), "mode": evm.get("mode"), "vault_usdc_balance": evm.get("vault_usdc_balance")},
        "chaos": chaos.info(),
    }


async def tool_get_open_timeouts() -> dict[str, Any]:
    async with SessionLocal() as session:
        rows = (await session.execute(
            select(PaymentTransaction).where(PaymentTransaction.status.in_(["AMBIGUOUS_TIMEOUT", "DISPUTED"]))
        )).scalars().all()
    by_status: dict[str, int] = {}
    for r in rows:
        by_status[r.status] = by_status.get(r.status, 0) + 1
    return {
        "open_count": len(rows),
        "open_usd": round(sum(float(r.amount_usd or 0.0) for r in rows), 2),
        "by_status": by_status,
        "sample": [{
            "ref": r.external_ref, "rail": r.rail, "status": r.status,
            "amount": r.amount, "currency": r.currency, "to_account_id": r.to_account_id,
        } for r in rows[:6]],
    }


def _sum_balances(r: dict[str, Any]) -> str:
    accts = r.get("accounts", [])
    usdc = next((a["balance"] for a in accts if a["id"] == "USDC_VAULT"), None)
    return f"{len(accts)} accounts · total ${r.get('total_usd', 0):,.0f} · USDC vault {usdc:,.0f}" if usdc is not None else f"{len(accts)} accounts · total ${r.get('total_usd', 0):,.0f}"


def _sum_fx(r: dict[str, Any]) -> str:
    rates = r.get("rates", {})
    return f"1 USD = {rates.get('UGX')} UGX · {rates.get('KES')} KES · {rates.get('NGN')} NGN ({r.get('source')})"


def _sum_forecast(r: dict[str, Any]) -> str:
    accts = r.get("accounts", {})
    mtn = accts.get("MTN_UG", {}).get("projected_24h_usd")
    return f"{r.get('model_version')} · MTN 24h ${mtn:,.0f} · corridor next 12h ${r.get('corridor_total_next_12h_usd', 0):,.0f}" if mtn is not None else f"{r.get('model_version')} forecast ready"


def _sum_rails(r: dict[str, Any]) -> str:
    rails = r.get("rails", [])
    tripped = sum(1 for x in rails if x.get("state") != "CLOSED")
    ck = r.get("clock", {})
    return (
        f"{len(rails)} rails · {tripped} tripped (circuit CLOSED = healthy) · "
        f"cutoff_active={ck.get('daily_cutoff_active')} · weekend_freeze={ck.get('weekend_freeze_active')} · "
        f"EVM={r.get('evm', {}).get('mode')}"
    )


def _sum_timeouts(r: dict[str, Any]) -> str:
    return f"{r.get('open_count', 0)} open timeouts (${r.get('open_usd', 0):,.0f}) · {r.get('by_status', {})}"


TOOLS: dict[str, dict[str, Any]] = {
    "get_balances": {
        "fn": tool_get_balances,
        "description": "Get current treasury account balances (native currency and USD) for all corridor accounts and the USDC vault.",
        "parameters": NO_ARGS_SCHEMA,
        "summarize": _sum_balances,
    },
    "get_fx_rates": {
        "fn": tool_get_fx_rates,
        "description": "Get live USD→UGX, KES, NGN FX rates and the data source.",
        "parameters": NO_ARGS_SCHEMA,
        "summarize": _sum_fx,
    },
    "get_burn_forecast": {
        "fn": tool_get_burn_forecast,
        "description": "Get the HOLT-2EXP-v1 24h projected burn per account and the 12h corridor outflow forecast.",
        "parameters": NO_ARGS_SCHEMA,
        "summarize": _sum_forecast,
    },
    "list_rails_health": {
        "fn": tool_list_rails_health,
        "description": "List rail circuit breaker states, bank cutoff/weekend clock status, EVM vault status and active chaos scenarios.",
        "parameters": NO_ARGS_SCHEMA,
        "summarize": _sum_rails,
    },
    "get_open_timeouts": {
        "fn": tool_get_open_timeouts,
        "description": "List open AMBIGUOUS_TIMEOUT / DISPUTED payment legs that still hold suspense funds.",
        "parameters": NO_ARGS_SCHEMA,
        "summarize": _sum_timeouts,
    },
}

TOOL_ORDER = ["get_balances", "get_fx_rates", "get_burn_forecast", "list_rails_health", "get_open_timeouts"]


def tool_specs() -> list[dict[str, Any]]:
    """Provider-agnostic tool specs (name / description / JSON schema)."""
    return [{"name": name, "description": t["description"], "parameters": t["parameters"]} for name, t in TOOLS.items()]


async def execute_tool(name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run one read-only tool. Returns {ok, result|error, latency_ms, summary}."""
    import time as _time
    entry = TOOLS.get(name)
    if entry is None:
        return {"ok": False, "error": f"UNKNOWN_TOOL: {name}", "latency_ms": 0.0, "summary": f"rejected unknown tool {name}"}
    t0 = _time.perf_counter()
    try:
        fn: Callable[..., Awaitable[dict[str, Any]]] = entry["fn"]
        result = await fn()
        lat = round((_time.perf_counter() - t0) * 1000, 2)
        try:
            summary = entry["summarize"](result)
        except Exception:
            summary = f"{name} returned {len(str(result))} chars"
        return {"ok": True, "result": result, "latency_ms": lat, "summary": summary}
    except Exception as exc:
        lat = round((_time.perf_counter() - t0) * 1000, 2)
        return {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:160]}", "latency_ms": lat, "summary": f"{name} failed: {type(exc).__name__}"}
