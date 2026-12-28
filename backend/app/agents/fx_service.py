"""Live FX rate service with TTL cache and deterministic fallback to configured corridor rates."""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any

import httpx

from ..config import FX_RATES_PER_USD, settings

_CACHE: dict[str, Any] = {"fetched_at": 0.0, "rates": dict(FX_RATES_PER_USD), "source": "STATIC_SEED", "last_error": None, "fetched_iso": ""}


async def get_fx_snapshot(force: bool = False) -> dict[str, Any]:
    now = time.time()
    if not force and now - _CACHE["fetched_at"] < settings.FX_CACHE_SECONDS:
        out = dict(_CACHE)
        out["cached"] = True
        out["rates"] = dict(_CACHE["rates"])
        return out

    rates = dict(FX_RATES_PER_USD)
    source = "FALLBACK_STATIC"
    err = None
    if settings.FX_LIVE_ENABLED:
        try:
            async with httpx.AsyncClient(timeout=3.5, trust_env=False) as client:
                r = await client.get(settings.FX_API_URL)
                r.raise_for_status()
                body = r.json()
                api_rates = body.get("rates") or {}
                for cur in ("UGX", "KES", "NGN"):
                    val = api_rates.get(cur)
                    if isinstance(val, (int, float)) and 0 < val < 100_000:
                        rates[cur] = round(float(val), 4)
                source = "LIVE_OPEN_ER_API"
                _CACHE["fetched_at"] = now
        except Exception as exc:
            err = f"{type(exc).__name__}: {str(exc)[:100]}"
            # Cache fallback for 15s so repeated cycles don't each block on network timeout
            _CACHE["fetched_at"] = now - settings.FX_CACHE_SECONDS + 15.0

    _CACHE["rates"] = dict(rates)
    _CACHE["source"] = source
    _CACHE["last_error"] = err
    _CACHE["fetched_iso"] = datetime.now(timezone.utc).isoformat()
    return {**_CACHE, "rates": dict(rates), "cached": False}
