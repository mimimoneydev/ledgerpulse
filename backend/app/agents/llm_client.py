"""Pluggable LLM flexibility layer (Section 4).

Supports OpenAI, Anthropic, and Google Gemini via environment variables, with automatic
fallback to the deterministic heuristic engine whenever no key is configured or an LLM
call fails/times out. LLMs enrich narrative reasoning ONLY — Policy Guard, spend caps,
amounts, recipients and idempotency remain 100% deterministic and non-LLM-overridable.
"""
from __future__ import annotations

import json
import os
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field

from ..config import settings


class NarrativeOutput(BaseModel):
    summary: str = Field(default="", max_length=900)
    highlights: list[str] = Field(default_factory=list, max_length=5)


def detect_llm_mode() -> dict[str, Any]:
    provider = os.getenv("LLM_PROVIDER", settings.LLM_PROVIDER).strip().lower()
    openai_key = os.getenv("OPENAI_API_KEY", settings.OPENAI_API_KEY or "")
    anthropic_key = os.getenv("ANTHROPIC_API_KEY", settings.ANTHROPIC_API_KEY or "")
    gemini_key = os.getenv("GEMINI_API_KEY", settings.GEMINI_API_KEY or "")

    effective = "deterministic"
    model = None
    if provider == "openai" or (provider == "auto" and openai_key):
        if openai_key:
            effective = "openai"
            model = os.getenv("LLM_MODEL", settings.LLM_MODEL or "gpt-4o-mini")
    elif provider == "anthropic" or (provider == "auto" and anthropic_key):
        if anthropic_key:
            effective = "anthropic"
            model = os.getenv("LLM_MODEL", settings.LLM_MODEL or "claude-3-5-haiku-latest")
    elif provider == "gemini" or (provider == "auto" and gemini_key):
        if gemini_key:
            effective = "gemini"
            model = os.getenv("LLM_MODEL", settings.LLM_MODEL or "gemini-2.0-flash")

    return {
        "provider": effective,
        "requested_provider": provider,
        "model": model,
        "mode_label": f"{effective.upper()} ({model})" if model else "Deterministic Heuristic (Zero-Key)",
        "llm_active": effective != "deterministic",
        "fallback_ready": True,
        "guardrail_policy": "Policy Guard & ledger execution are strictly deterministic and never LLM-overridable.",
    }


async def enrich_narrative(
    *,
    agent_role: str,
    context: dict[str, Any],
    deterministic_summary: str,
    timeout_seconds: float = 10.0,
) -> dict[str, Any]:
    """Optionally enrich an agent narrative with an LLM. Always returns safely."""
    mode = detect_llm_mode()
    if not mode["llm_active"]:
        return {"summary": deterministic_summary, "highlights": [], "llm_enriched": False, "mode": "deterministic"}

    system_prompt = (
        f"You are the {agent_role} in LedgerPulse, an autonomous African treasury orchestrator. "
        "Given structured JSON telemetry (do not invent numbers or propose new destinations), write a crisp "
        "2-sentence executive treasury reasoning summary and up to 3 short bullet highlights. "
        "Never mention bypassing Policy Guard or approvals. Return STRICT JSON: {\"summary\": str, \"highlights\": [str]}."
    )
    user_payload = json.dumps({"deterministic_summary": deterministic_summary, "context": context}, default=str)[:6000]

    try:
        if mode["provider"] == "openai":
            api_key = os.getenv("OPENAI_API_KEY", settings.OPENAI_API_KEY or "")
            async with httpx.AsyncClient(timeout=timeout_seconds) as client:
                r = await client.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers={"Authorization": f"Bearer {api_key}"},
                    json={
                        "model": mode["model"],
                        "response_format": {"type": "json_object"},
                        "messages": [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_payload}],
                        "temperature": 0.2,
                    },
                )
                r.raise_for_status()
                content = r.json()["choices"][0]["message"]["content"]
                parsed = NarrativeOutput.model_validate_json(content)
                return {"summary": parsed.summary or deterministic_summary, "highlights": parsed.highlights, "llm_enriched": True, "mode": f"openai:{mode['model']}"}

        if mode["provider"] == "anthropic":
            api_key = os.getenv("ANTHROPIC_API_KEY", settings.ANTHROPIC_API_KEY or "")
            async with httpx.AsyncClient(timeout=timeout_seconds) as client:
                r = await client.post(
                    "https://api.anthropic.com/v1/messages",
                    headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"},
                    json={
                        "model": mode["model"],
                        "max_tokens": 400,
                        "system": system_prompt,
                        "messages": [{"role": "user", "content": user_payload}],
                    },
                )
                r.raise_for_status()
                content = "".join(b.get("text", "") for b in r.json().get("content", []) if b.get("type") == "text")
                start, end = content.find("{"), content.rfind("}") + 1
                parsed = NarrativeOutput.model_validate_json(content[start:end])
                return {"summary": parsed.summary or deterministic_summary, "highlights": parsed.highlights, "llm_enriched": True, "mode": f"anthropic:{mode['model']}"}

        if mode["provider"] == "gemini":
            api_key = os.getenv("GEMINI_API_KEY", settings.GEMINI_API_KEY or "")
            async with httpx.AsyncClient(timeout=timeout_seconds) as client:
                r = await client.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{mode['model']}:generateContent?key={api_key}",
                    json={
                        "systemInstruction": {"parts": [{"text": system_prompt}]},
                        "contents": [{"parts": [{"text": user_payload}]}],
                        "generationConfig": {"response_mime_type": "application/json", "temperature": 0.2},
                    },
                )
                r.raise_for_status()
                content = r.json()["candidates"][0]["content"]["parts"][0]["text"]
                parsed = NarrativeOutput.model_validate_json(content)
                return {"summary": parsed.summary or deterministic_summary, "highlights": parsed.highlights, "llm_enriched": True, "mode": f"gemini:{mode['model']}"}
    except Exception as exc:
        return {
            "summary": deterministic_summary,
            "highlights": [],
            "llm_enriched": False,
            "mode": f"fallback_after_error:{type(exc).__name__}",
        }

    return {"summary": deterministic_summary, "highlights": [], "llm_enriched": False, "mode": "deterministic"}
