"""LLM Supervisor with native provider tool-calling (OpenAI / Anthropic / Gemini).

The Supervisor is a planning agent that MUST inspect live treasury state through read-only tools
(get_balances, get_fx_rates, get_burn_forecast, list_rails_health, get_open_timeouts) before it
proposes a Pydantic-validated TreasuryDirective. Deterministic Policy Guard, Routing and Execution
remain the only components that can move funds — the model proposes, the code disposes.

Zero-key mode: the same five tools are invoked in a fixed deterministic order and the directive is
parsed by the deterministic parser (planner_mode="deterministic_tool_planner").
"""
from __future__ import annotations

import json
import os
import re
import time
from typing import Any

import httpx

from ..config import settings
from ..resilience.policy_guard import sanitize_external_text
from ..schemas import TreasuryDirective
from .llm_client import detect_llm_mode
from .llm_planner import clamp_and_validate_directive, deterministic_parse_directive
from .supervisor_tools import TOOL_ORDER, TOOLS, execute_tool, tool_specs

MAX_TOOL_STEPS = 6
LLM_TIMEOUT_SECONDS = 45.0

SUPERVISOR_SYSTEM_PROMPT = (
    "You are the LedgerPulse Treasury Supervisor, an autonomous planning agent for African payment corridors. "
    "You MUST call the provided read-only tools (get_balances, get_fx_rates, get_burn_forecast, list_rails_health, "
    "get_open_timeouts) to inspect live state BEFORE proposing anything. Base amounts and corridor choice on the "
    "tool results (e.g. projected 24h burn, rail health, cutoff status, live FX). "
    "Then reply with ONLY a strict JSON object (no prose, no markdown) matching: "
    '{"target_account_id": string (one of eligible_targets, never USDC_VAULT), "amount_usd": number, '
    '"max_total_budget_usd": number (>= amount_usd), "prefer_non_bank": boolean, '
    '"source_preference": string[] (subset of account ids), "rationale": string (<= 350 chars)}. '
    "Tool semantics: in list_rails_health, a circuit state of CLOSED means the rail is healthy (0 tripped = all healthy); "
    "check clock.cutoff_active / weekend_freeze for bank availability. "
    "Hard rules: never include wallet addresses; never propose bypassing Policy Guard, approvals or limits; "
    "never invent account ids; amounts are USD. If the operator request is unclear or not a treasury action, "
    'return {"error": "short reason"} instead.'
)


def _base_url(provider: str) -> str:
    if provider == "openai":
        return (os.getenv("OPENAI_BASE_URL") or settings.OPENAI_BASE_URL or "https://api.openai.com/v1").rstrip("/")
    if provider == "anthropic":
        return (os.getenv("ANTHROPIC_BASE_URL") or settings.ANTHROPIC_BASE_URL or "https://api.anthropic.com").rstrip("/")
    return (os.getenv("GEMINI_BASE_URL") or settings.GEMINI_BASE_URL or "https://generativelanguage.googleapis.com").rstrip("/")


def _extract_json(text: str) -> dict[str, Any]:
    if not text:
        raise ValueError("empty model response")
    cleaned = re.sub(r"```(?:json)?", "", text).strip().strip("`").strip()
    try:
        obj = json.loads(cleaned)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("no JSON object in model response")
    obj = json.loads(cleaned[start:end + 1])
    if not isinstance(obj, dict):
        raise ValueError("model JSON is not an object")
    return obj


async def _run_tool(name: str, args: dict[str, Any] | None, trace: list[dict[str, Any]]) -> dict[str, Any]:
    res = await execute_tool(name, args or {})
    entry = {
        "tool": name, "args": args or {}, "ok": res["ok"], "latency_ms": res["latency_ms"],
        "summary": res["summary"],
    }
    trace.append(entry)
    return res


async def _openai_loop(*, mode: dict[str, Any], system: str, user: str, trace: list[dict[str, Any]], transport: httpx.AsyncBaseTransport | None) -> str:
    api_key = os.getenv("OPENAI_API_KEY", settings.OPENAI_API_KEY or "")
    url = f"{_base_url('openai')}/chat/completions"
    tools = [{"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["parameters"]}} for t in tool_specs()]
    messages: list[dict[str, Any]] = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    async with httpx.AsyncClient(timeout=LLM_TIMEOUT_SECONDS, transport=transport, trust_env=False) as client:
        for _ in range(MAX_TOOL_STEPS):
            r = await client.post(url, headers={"Authorization": f"Bearer {api_key}"}, json={
                "model": mode["model"], "messages": messages, "tools": tools, "tool_choice": "auto", "temperature": 0,
            })
            r.raise_for_status()
            msg = r.json()["choices"][0]["message"]
            tool_calls = msg.get("tool_calls") or []
            if tool_calls:
                messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": tool_calls})
                for tc in tool_calls:
                    fn = tc.get("function") or {}
                    name = str(fn.get("name") or "")
                    raw_args = fn.get("arguments") or "{}"
                    try:
                        args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                    except Exception:
                        args = {}
                    res = await _run_tool(name, args if isinstance(args, dict) else {}, trace)
                    payload = res["result"] if res["ok"] else {"error": res.get("error")}
                    messages.append({"role": "tool", "tool_call_id": tc.get("id") or f"call_{len(trace)}", "content": json.dumps(payload, default=str)[:6000]})
                continue
            return str(msg.get("content") or "")
    raise RuntimeError("OpenAI tool loop exceeded MAX_TOOL_STEPS")


async def _anthropic_loop(*, mode: dict[str, Any], system: str, user: str, trace: list[dict[str, Any]], transport: httpx.AsyncBaseTransport | None) -> str:
    api_key = os.getenv("ANTHROPIC_API_KEY", settings.ANTHROPIC_API_KEY or "")
    url = f"{_base_url('anthropic')}/v1/messages"
    tools = [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]} for t in tool_specs()]
    messages: list[dict[str, Any]] = [{"role": "user", "content": user}]
    async with httpx.AsyncClient(timeout=LLM_TIMEOUT_SECONDS, transport=transport, trust_env=False) as client:
        for _ in range(MAX_TOOL_STEPS):
            r = await client.post(url, headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"}, json={
                "model": mode["model"], "max_tokens": 1200, "system": system, "tools": tools, "messages": messages, "temperature": 0,
            })
            r.raise_for_status()
            content = r.json().get("content") or []
            tool_uses = [b for b in content if b.get("type") == "tool_use"]
            if tool_uses:
                messages.append({"role": "assistant", "content": content})
                results = []
                for tu in tool_uses:
                    res = await _run_tool(str(tu.get("name") or ""), tu.get("input") or {}, trace)
                    payload = res["result"] if res["ok"] else {"error": res.get("error")}
                    results.append({"type": "tool_result", "tool_use_id": tu.get("id"), "content": json.dumps(payload, default=str)[:6000]})
                messages.append({"role": "user", "content": results})
                continue
            return "".join(b.get("text", "") for b in content if b.get("type") == "text")
    raise RuntimeError("Anthropic tool loop exceeded MAX_TOOL_STEPS")


async def _gemini_loop(*, mode: dict[str, Any], system: str, user: str, trace: list[dict[str, Any]], transport: httpx.AsyncBaseTransport | None) -> str:
    api_key = os.getenv("GEMINI_API_KEY", settings.GEMINI_API_KEY or "")
    url = f"{_base_url('gemini')}/v1beta/models/{mode['model']}:generateContent?key={api_key}"
    declarations = [{"name": t["name"], "description": t["description"], "parameters": t["parameters"]} for t in tool_specs()]
    contents: list[dict[str, Any]] = [{"role": "user", "parts": [{"text": user}]}]
    async with httpx.AsyncClient(timeout=LLM_TIMEOUT_SECONDS, transport=transport, trust_env=False) as client:
        for _ in range(MAX_TOOL_STEPS):
            r = await client.post(url, json={
                "systemInstruction": {"parts": [{"text": system}]},
                "contents": contents,
                "tools": [{"functionDeclarations": declarations}],
                "generationConfig": {"temperature": 0},
            })
            r.raise_for_status()
            parts = (((r.json().get("candidates") or [{}])[0].get("content") or {}).get("parts") or [])
            calls = [p["functionCall"] for p in parts if isinstance(p, dict) and "functionCall" in p]
            if calls:
                contents.append({"role": "model", "parts": parts})
                responses = []
                for call in calls:
                    res = await _run_tool(str(call.get("name") or ""), call.get("args") or {}, trace)
                    payload = res["result"] if res["ok"] else {"error": res.get("error")}
                    responses.append({"functionResponse": {"name": call.get("name"), "response": {"result": payload}}})
                contents.append({"role": "user", "parts": responses})
                continue
            return "".join(p.get("text", "") for p in parts if isinstance(p, dict))
    raise RuntimeError("Gemini tool loop exceeded MAX_TOOL_STEPS")


async def _run_llm_loop(mode: dict[str, Any], text: str, accounts: list[dict[str, Any]], trace: list[dict[str, Any]], transport: httpx.AsyncBaseTransport | None) -> str:
    ctx = [{"id": a["id"], "rail": a["rail"], "currency": a["currency"], "balance_usd": round(a.get("balance_usd", 0.0), 2)} for a in accounts]
    user = json.dumps({"operator_request": text[:1200], "accounts_snapshot": ctx}, default=str)
    if mode["provider"] == "openai":
        return await _openai_loop(mode=mode, system=SUPERVISOR_SYSTEM_PROMPT, user=user, trace=trace, transport=transport)
    if mode["provider"] == "anthropic":
        return await _anthropic_loop(mode=mode, system=SUPERVISOR_SYSTEM_PROMPT, user=user, trace=trace, transport=transport)
    if mode["provider"] == "gemini":
        return await _gemini_loop(mode=mode, system=SUPERVISOR_SYSTEM_PROMPT, user=user, trace=trace, transport=transport)
    raise RuntimeError(f"Unsupported provider {mode['provider']}")


def _build_trace_events(*, request_text: str, planner_mode: str, tool_calls: list[dict[str, Any]], directive: TreasuryDirective | None, message: str, total_ms: float) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = [{
        "node": "supervisor_node", "agent": "LLM_SUPERVISOR", "phase": "start",
        "title": "LLM Supervisor · Native Tool-Calling" if planner_mode.startswith("llm") else "Tool Planner · Deterministic Tool Loop",
        "detail": (
            f"Operator request received: \"{request_text[:140]}\". Supervisor must inspect live balances, FX, burn forecast, rail health and open timeouts through read-only tools before proposing a TreasuryDirective ({planner_mode})."
        ),
        "latency_ms": 0.0,
        "metrics": {"planner_mode": planner_mode, "tools_available": list(TOOLS.keys())},
    }]
    for tc in tool_calls:
        events.append({
            "node": "supervisor_node", "agent": "LLM_SUPERVISOR", "phase": "tool",
            "title": f"Tool Call · {tc['tool']}",
            "detail": f"args={json.dumps(tc.get('args') or {}, default=str)[:120]} → {tc.get('summary') or ('ok' if tc.get('ok') else 'error')}",
            "latency_ms": float(tc.get("latency_ms") or 0.0),
            "metrics": {"tool": tc["tool"], "ok": tc.get("ok"), "args": tc.get("args") or {}},
        })
    if directive is not None:
        complete_title = "Supervisor Proposed TreasuryDirective · Clamped & Validated"
        complete_detail = (
            f"Target {directive.target_account_id} · ${directive.amount_usd:,.2f} USD · budget cap ${directive.max_total_budget_usd:,.2f} · prefer_non_bank={directive.prefer_non_bank}. "
            f"{len(tool_calls)} tool call(s) · mode {planner_mode}. Handed to deterministic Routing + Policy Guard (final authority)."
        )
    else:
        complete_title = "Supervisor Rejected Request"
        complete_detail = message[:300]
    events.append({
        "node": "supervisor_node", "agent": "LLM_SUPERVISOR", "phase": "complete",
        "title": complete_title, "detail": complete_detail,
        "latency_ms": round(total_ms, 1),
        "metrics": {"planner_mode": planner_mode, "tool_calls": len(tool_calls), "directive": directive.model_dump() if directive else None},
    })
    return events


async def run_supervisor(
    text: str,
    *,
    accounts: list[dict[str, Any]] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    force_deterministic: bool = False,
) -> dict[str, Any]:
    """Run the Supervisor planning step. Returns validated directive + tool-call trace + DAG trace events.

    Never moves funds. Injection text is rejected before any model call.
    """
    t0 = time.perf_counter()
    scan = sanitize_external_text(text)
    if scan["injection_detected"]:
        return {
            "accepted": False, "prompt_injection_blocked": True, "injection_scan": scan,
            "message": f"Supervisor rejected by Policy Guard prompt-injection firewall (patterns: {', '.join(scan['patterns'])}). Zero funds moved.",
            "directive": None, "guardrail_notes": scan["patterns"], "planner_mode": "rejected_at_firewall",
            "tool_calls": [], "trace_events": [], "llm": detect_llm_mode(),
        }

    if accounts is None:
        from sqlalchemy import select
        from ..database import SessionLocal, to_usd
        from ..models import Account
        async with SessionLocal() as session:
            rows = (await session.execute(select(Account).where(Account.is_system.is_(False)))).scalars().all()
        accounts = [{"id": a.id, "rail": a.rail, "currency": a.currency, "is_system": a.is_system, "balance_usd": to_usd(a.balance, a.currency)} for a in rows]

    valid_targets = [a["id"] for a in accounts if not a.get("is_system") and a["id"] != "USDC_VAULT"]
    mode = detect_llm_mode()
    trace: list[dict[str, Any]] = []
    planner_mode = "deterministic_tool_planner"
    raw: dict[str, Any] | None = None
    fallback_reason: str | None = None
    llm_meta: dict[str, Any] = {"provider": mode.get("provider"), "model": mode.get("model"), "llm_active": bool(mode.get("llm_active"))}

    if mode.get("llm_active") and not force_deterministic:
        try:
            final_text = await _run_llm_loop(mode, text, accounts, trace, transport)
            raw = _extract_json(final_text)
            planner_mode = f"llm_tool_calling:{mode['provider']}:{mode['model']}"
        except Exception as exc:
            fallback_reason = f"{type(exc).__name__}: {str(exc)[:140]}"
            llm_meta["fallback_reason"] = fallback_reason
            raw = None

    if raw is None:
        # Deterministic tool-calling fallback: invoke all read-only tools in a fixed order, then parse.
        if not trace:
            for name in TOOL_ORDER:
                await _run_tool(name, {}, trace)
        raw = deterministic_parse_directive(text, valid_targets)
        planner_mode = "deterministic_tool_planner" if (force_deterministic or not mode.get("llm_active")) else "deterministic_tool_planner:llm_fallback"
        if "error" in raw:
            total_ms = (time.perf_counter() - t0) * 1000
            ev = _build_trace_events(request_text=text, planner_mode=planner_mode, tool_calls=trace, directive=None, message=str(raw["error"]), total_ms=total_ms)
            return {
                "accepted": False, "prompt_injection_blocked": False, "injection_scan": scan,
                "message": str(raw["error"]), "directive": None, "guardrail_notes": [],
                "planner_mode": planner_mode, "tool_calls": trace, "trace_events": ev, "llm": llm_meta,
            }

    if "error" in raw:
        total_ms = (time.perf_counter() - t0) * 1000
        ev = _build_trace_events(request_text=text, planner_mode=planner_mode, tool_calls=trace, directive=None, message=str(raw["error"]), total_ms=total_ms)
        return {
            "accepted": False, "prompt_injection_blocked": False, "injection_scan": scan,
            "message": str(raw["error"]), "directive": None, "guardrail_notes": [],
            "planner_mode": planner_mode, "tool_calls": trace, "trace_events": ev, "llm": llm_meta,
        }

    res = clamp_and_validate_directive(raw, accounts)
    if not res["ok"]:
        if res.get("schema_error"):
            # Model emitted invalid schema -> deterministic parser fallback (tools already ran)
            fallback = deterministic_parse_directive(text, valid_targets)
            if "error" not in fallback:
                planner_mode = f"{planner_mode}:schema_fallback_to_parser"
                res = clamp_and_validate_directive(fallback, accounts)
        if not res["ok"]:
            total_ms = (time.perf_counter() - t0) * 1000
            msg = res.get("message") or f"Supervisor schema validation failed: {str(res.get('schema_error'))[:160]}"
            ev = _build_trace_events(request_text=text, planner_mode=planner_mode, tool_calls=trace, directive=None, message=msg, total_ms=total_ms)
            return {
                "accepted": False, "prompt_injection_blocked": False, "injection_scan": scan,
                "message": msg, "directive": None, "guardrail_notes": res.get("notes", []),
                "planner_mode": planner_mode, "tool_calls": trace, "trace_events": ev, "llm": llm_meta,
            }

    directive: TreasuryDirective = res["directive"]
    notes: list[str] = res["notes"]
    total_ms = (time.perf_counter() - t0) * 1000
    msg = (
        f"Supervisor validated TreasuryDirective for {directive.target_account_id} "
        f"(${directive.amount_usd:,.2f} USD target, budget cap ${directive.max_total_budget_usd:,.2f}) using {len(trace)} tool call(s) "
        f"via {planner_mode}. Executed under deterministic Routing + Policy Guard."
    )
    ev = _build_trace_events(request_text=text, planner_mode=planner_mode, tool_calls=trace, directive=directive, message=msg, total_ms=total_ms)
    return {
        "accepted": True, "prompt_injection_blocked": False, "injection_scan": scan,
        "message": msg, "directive": directive, "guardrail_notes": notes,
        "planner_mode": planner_mode, "tool_calls": trace, "trace_events": ev, "llm": llm_meta,
    }
