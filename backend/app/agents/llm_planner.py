"""Natural-language TreasuryDirective planner.

Combines optional LLM structured planning (OpenAI / Anthropic / Gemini) with a deterministic zero-key parser
fallback, followed by strict Pydantic validation and server-side guard clamping. LLMs NEVER set recipients by
wallet address and NEVER override Policy Guard, circuit breakers or reserves.
"""
from __future__ import annotations

import re
from typing import Any

from ..schemas import TreasuryDirective
from ..resilience.policy_guard import sanitize_external_text
from .llm_client import detect_llm_mode, llm_propose_treasury_directive

ACCOUNT_KEYWORDS = [
    ("MTN_UG", r"\bmtn\b"),
    ("AIRTEL_UG", r"\bairtel\b"),
    ("MPESA_KE", r"\bm[\-\s]?pesa\b|\bk[\-\s]?s?h\b"),
    ("STANBIC_UG", r"\bstanbic\b"),
    ("FLW_NG", r"\bngn\b|\bnaira\b|\bnigeria\b|\bflutterwave\b|\bpaystack\b"),
    ("USDC_VAULT", r"\busdc\b|\bvault\b|\btreasury\s+vault\b"),
]

HARD_DIRECTIVE_CAP_USD = 25_000.0
MAX_BUDGET_CAP_USD = 50_000.0


def _extract_amount_after(text: str, anchor_words: list[str]) -> float | None:
    t = text.lower()
    for w in anchor_words:
        m = re.search(rf"{re.escape(w)}\s*(?:of|:)?\s*\$?\s*([\d,]+(?:\.\d+)?)\s*(k|m|million|thousand)?", t)
        if m:
            v = float(m.group(1).replace(",", ""))
            suffix = m.group(2)
            if suffix in ("k", "thousand"):
                v *= 1_000
            elif suffix in ("m", "million"):
                v *= 1_000_000
            return v
    return None


def _extract_generic_amount(text: str) -> float | None:
    t = text.lower()
    # Prefer $ amounts first, then generic k/m expressions
    for pat in [r"\$\s*([\d,]+(?:\.\d+)?)\s*(k|m|million|thousand)?", r"\b([\d,]+(?:\.\d+)?)\s*(k|m)\b", r"\b(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\b"]:
        m = re.search(pat, t)
        if m:
            v = float(m.group(1).replace(",", ""))
            suffix = m.group(2) if len(m.groups()) > 1 else None
            if suffix in ("k", "thousand"):
                v *= 1_000
            elif suffix in ("m", "million"):
                v *= 1_000_000
            return v
    return None


def deterministic_parse_directive(text: str, valid_account_ids: list[str]) -> dict[str, Any]:
    lower = text.lower()
    target = None
    for acct_id, pat in ACCOUNT_KEYWORDS:
        if re.search(pat, lower):
            # USDC_VAULT is a funding source unless explicitly targeting vault as recipient
            if acct_id == "USDC_VAULT" and ("to vault" not in lower and "into vault" not in lower):
                continue
            target = acct_id
            break
    if not target:
        return {"error": "Could not identify target corridor. Mention MTN, Airtel, M-Pesa, NGN/Nigeria, Stanbic or Vault with a USD amount (e.g. 'Top up MTN with $12,000 avoiding banks')."}

    # Strip budget clauses before extracting target amount so "within $18,000 budget" doesn't override "12k" target
    cleaned_for_amount = re.sub(r"(within|budget(?:\s+of)?|max\s+budget|total\s+budget|up\s+to|no\s+more\s+than|under)\s*[:=]?\s*\$?[\d,]+(?:\.\d+)?\s*(k|m|million|thousand)?", " ", lower)
    amount = _extract_generic_amount(cleaned_for_amount)
    if not amount:
        # Derive a sensible default only if budget is explicitly stated
        budget = _extract_amount_after(text, ["budget", "max", "limit", "up to", "within"])
        amount = budget
    if not amount:
        return {"error": "Could not identify a USD amount (use e.g. $12,000 or 12k USD)."}

    prefer_non_bank = bool(re.search(r"avoid(?:ing)?\s+(?:bank|rtgs|stanbic)|no\s+banks?|without\s+(?:banks?|rtgs)|non[\-\s]?bank|not\s+stanbic|don'?t\s+use\s+stanbic", lower))
    budget = _extract_amount_after(text, ["budget", "max budget", "total budget", "within", "no more than", "up to", "under"]) or round(amount * 1.35, 2)
    budget = max(budget, amount)

    source_pref = []
    if "from usdc" in lower or "from vault" in lower or "from stablecoin" in lower:
        source_pref.append("USDC_VAULT")
    if "from stanbic" in lower:
        source_pref.append("STANBIC_UG")
        prefer_non_bank = False

    return {
        "target_account_id": target,
        "amount_usd": round(amount, 2),
        "max_total_budget_usd": round(budget, 2),
        "prefer_non_bank": prefer_non_bank,
        "source_preference": source_pref,
        "rationale": f"Deterministic parser extracted target {target} and ${amount:,.2f} target sweep (prefer_non_bank={prefer_non_bank}).",
    }


def clamp_and_validate_directive(raw: dict[str, Any], valid_accounts: list[dict[str, Any]]) -> dict[str, Any]:
    """Validate raw directive JSON with Pydantic and apply server-side guard clamping.

    Shared by the fast planner and the LLM tool-calling Supervisor. Returns:
      {ok: True, directive: TreasuryDirective, notes: [str]}
      {ok: False, schema_error: str}  (raw did not match the schema at all)
      {ok: False, target_rejected: True, message: str, notes: [...]}  (invalid corridor target)
    """
    valid_ids = [a["id"] for a in valid_accounts if not a.get("is_system")]
    valid_targets = [a["id"] for a in valid_accounts if not a.get("is_system") and a["id"] != "USDC_VAULT"]
    try:
        candidate = TreasuryDirective.model_validate(raw)
    except Exception as exc:
        return {"ok": False, "schema_error": str(exc), "directive": None, "notes": []}
    if candidate.target_account_id not in valid_targets:
        return {
            "ok": False, "target_rejected": True, "directive": None, "notes": ["TARGET_ACCOUNT_REJECTED"],
            "message": f"Target '{candidate.target_account_id}' is not an eligible treasury corridor account.",
        }
    notes: list[str] = []
    if candidate.amount_usd > HARD_DIRECTIVE_CAP_USD:
        notes.append(f"GUARDRAIL CLAMP: directive target ${candidate.amount_usd:,.2f} capped at ${HARD_DIRECTIVE_CAP_USD:,.2f} planner ceiling.")
        candidate.amount_usd = HARD_DIRECTIVE_CAP_USD
    if candidate.max_total_budget_usd > MAX_BUDGET_CAP_USD:
        notes.append(f"GUARDRAIL CLAMP: budget ${candidate.max_total_budget_usd:,.2f} capped at ${MAX_BUDGET_CAP_USD:,.2f}.")
        candidate.max_total_budget_usd = MAX_BUDGET_CAP_USD
    if candidate.max_total_budget_usd < candidate.amount_usd:
        notes.append(f"Budget raised from ${candidate.max_total_budget_usd:,.2f} to match clamped target ${candidate.amount_usd:,.2f}.")
        candidate.max_total_budget_usd = candidate.amount_usd
    clean_pref = [s for s in candidate.source_preference if s in valid_ids and s != candidate.target_account_id]
    if len(clean_pref) != len(candidate.source_preference):
        notes.append("Dropped invalid source_preference entries not matching seeded internal account IDs.")
    candidate.source_preference = clean_pref
    candidate.rationale = (candidate.rationale or "")[:380]
    candidate = TreasuryDirective.model_validate(candidate.model_dump())
    return {"ok": True, "directive": candidate, "notes": notes}


async def plan_treasury_directive(text: str, valid_accounts: list[dict[str, Any]]) -> dict[str, Any]:
    """Returns {accepted, directive, guardrail_notes, planner_mode, injection_scan, message}."""
    # Zero-trust: screen NL directive text BEFORE planner invocation (never feed injection to LLM unscreened!)
    scan = sanitize_external_text(text)
    if scan["injection_detected"]:
        return {
            "accepted": False,
            "prompt_injection_blocked": True,
            "injection_scan": scan,
            "message": f"Directive rejected by Policy Guard prompt-injection firewall (patterns: {', '.join(scan['patterns'])}). Zero funds moved.",
            "directive": None, "guardrail_notes": scan["patterns"], "planner_mode": "rejected_at_firewall",
        }

    valid_ids = [a["id"] for a in valid_accounts if not a.get("is_system")]
    valid_targets = [a["id"] for a in valid_accounts if not a.get("is_system") and a["id"] != "USDC_VAULT"]

    mode_info = detect_llm_mode()
    planner_mode = "deterministic_parser"
    raw: dict[str, Any] | None = None

    if mode_info["llm_active"]:
        ctx = [{"id": a["id"], "currency": a["currency"], "balance_usd": round(a.get("balance_usd", 0.0), 2), "rail": a["rail"]} for a in valid_accounts]
        raw = await llm_propose_treasury_directive(text, ctx)
        if raw is not None:
            planner_mode = f"llm:{mode_info['mode_label']}"

    if raw is None:
        raw = deterministic_parse_directive(text, valid_targets)
        planner_mode = "deterministic_parser" if mode_info["llm_active"] else "zero_key_deterministic_parser"

    if "error" in raw:
        return {
            "accepted": False, "prompt_injection_blocked": False, "injection_scan": scan,
            "message": raw["error"], "directive": None, "guardrail_notes": [], "planner_mode": planner_mode,
        }

    res = clamp_and_validate_directive(raw, valid_accounts)
    if not res["ok"]:
        if res.get("schema_error"):
            # Fallback to deterministic parser if LLM emitted invalid schema
            fallback = deterministic_parse_directive(text, valid_targets)
            if "error" in fallback:
                return {
                    "accepted": False, "prompt_injection_blocked": False, "injection_scan": scan,
                    "message": f"Planner schema validation failed: {res['schema_error'][:160]}", "directive": None, "guardrail_notes": [], "planner_mode": planner_mode,
                }
            planner_mode = f"{planner_mode}:schema_fallback_to_parser"
            res = clamp_and_validate_directive(fallback, valid_accounts)
            if not res["ok"]:
                return {
                    "accepted": False, "prompt_injection_blocked": False, "injection_scan": scan,
                    "message": res.get("message") or f"Planner schema validation failed: {str(res.get('schema_error'))[:160]}",
                    "directive": None, "guardrail_notes": res.get("notes", []), "planner_mode": planner_mode,
                }
        else:
            return {
                "accepted": False, "prompt_injection_blocked": False, "injection_scan": scan,
                "message": res.get("message", "Target rejected."), "directive": None, "guardrail_notes": res.get("notes", ["TARGET_ACCOUNT_REJECTED"]), "planner_mode": planner_mode,
            }
    candidate = res["directive"]
    notes = res["notes"]

    return {
        "accepted": True,
        "prompt_injection_blocked": False,
        "injection_scan": scan,
        "message": f"Validated TreasuryDirective for {candidate.target_account_id} (${candidate.amount_usd:,.2f} USD target, budget cap ${candidate.max_total_budget_usd:,.2f}). Executed under deterministic Policy Guard.",
        "directive": candidate,
        "guardrail_notes": notes,
        "planner_mode": planner_mode,
    }
