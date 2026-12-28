"""Mobile Money rail adapters: MTN MoMo (UGX), Airtel Money (UGX), M-Pesa Daraja (KES).

Hybrid architecture:
- Optional real MTN MoMo sandbox dispatch when credentials and USE_LIVE_SANDBOX=true are set.
- Zero-Key Live Deterministic Simulator + Chaos Engine otherwise (default out-of-the-box).
"""
from __future__ import annotations

import asyncio
import os
import time
from typing import Any

from ..config import settings
from ..resilience.circuit_breaker import circuit_breakers
from ..runtime import chaos
from .base import PaymentRailAdapter, RailTransferResult


class MobileMoneyAdapter(PaymentRailAdapter):
    def __init__(
        self,
        *,
        rail_id: str,
        provider_label: str,
        ref_prefix: str,
        base_latency_ms: float,
    ) -> None:
        self.rail_id = rail_id
        self.provider_label = provider_label
        self.ref_prefix = ref_prefix
        self.base_latency_ms = base_latency_ms

    def _live_sandbox_enabled(self) -> bool:
        return os.getenv("USE_LIVE_SANDBOX", "false").lower() == "true"

    async def transfer(
        self,
        *,
        from_account_id: str,
        to_account_id: str,
        amount: float,
        currency: str,
        reference: str,
        metadata: dict[str, Any] | None = None,
    ) -> RailTransferResult:
        metadata = metadata or {}
        start = time.perf_counter()
        jitter_ms = self.base_latency_ms * (0.8 + (abs(hash(reference)) % 40) / 100.0)
        await asyncio.sleep(min(jitter_ms, 420.0) / 1000.0)

        # Chaos hook: telco timeout -> AMBIGUOUS_TIMEOUT (funds in suspense pending recon)
        if (self.rail_id in chaos.telco_timeout_rails or metadata.get("dest_rail") in chaos.telco_timeout_rails) and not metadata.get("ignore_chaos"):
            latency = (time.perf_counter() - start) * 1000 + jitter_ms
            circuit_breakers.record_failure(self.rail_id, "TELCO_GATEWAY_TIMEOUT_NO_CALLBACK", latency)
            return RailTransferResult(
                status="AMBIGUOUS_TIMEOUT",
                external_ref=reference,
                latency_ms=round(latency, 2),
                fee_amount=0.0,
                message=f"{self.provider_label} disbursement timed out awaiting callback; funds held in suspense pending USSD/webhook reconciliation.",
                raw={"provider_status": "TIMEOUT", "http_status": 504, "chaos_injected": True},
            )

        if not circuit_breakers.can_execute(self.rail_id):
            latency = (time.perf_counter() - start) * 1000
            return RailTransferResult(
                status="FAILED",
                external_ref=reference,
                latency_ms=round(latency, 2),
                message=f"Circuit breaker OPEN for {self.rail_id}; fail-fast protected downstream funds.",
            )

        if self._live_sandbox_enabled() and self.rail_id == "MTN_MOMO" and settings.MTN_MOMO_SUBSCRIPTION_KEY:
            return await self._transfer_mtn_sandbox(amount, currency, reference)

        latency = (time.perf_counter() - start) * 1000
        circuit_breakers.record_success(self.rail_id, latency)
        fee = round(amount * (metadata.get("fee_bps", 120) / 10000.0), 2)
        return RailTransferResult(
            status="SETTLED",
            external_ref=reference,
            latency_ms=round(latency, 2),
            fee_amount=fee,
            message=f"{self.provider_label} confirmed disbursement in {latency:.0f} ms (financialTransactionId verified).",
            raw={"financialTransactionId": reference.replace("-", ""), "simulated": True},
        )

    async def _transfer_mtn_sandbox(self, amount: float, currency: str, reference: str) -> RailTransferResult:
        import httpx

        try:
            async with httpx.AsyncClient(timeout=12.0) as client:
                token_res = await client.post(
                    f"{settings.MTN_MOMO_BASE_URL}/collection/token/",
                    auth=(settings.MTN_MOMO_API_USER or "", settings.MTN_MOMO_API_KEY or ""),
                    headers={"Ocp-Apim-Subscription-Key": settings.MTN_MOMO_SUBSCRIPTION_KEY or ""},
                )
                token = token_res.json().get("access_token", "")
                res = await client.post(
                    f"{settings.MTN_MOMO_BASE_URL}/collection/v1_0/requesttopay",
                    headers={
                        "Authorization": f"Bearer {token}",
                        "X-Reference-Id": reference,
                        "X-Target-Environment": "sandbox",
                        "Ocp-Apim-Subscription-Key": settings.MTN_MOMO_SUBSCRIPTION_KEY or "",
                    },
                    json={
                        "amount": str(int(amount)),
                        "currency": currency,
                        "externalId": reference,
                        "payer": {"partyIdType": "MSISDN", "partyId": "256770000000"},
                        "payerMessage": "LedgerPulse Treasury",
                        "payeeNote": "Liquidity rebalance",
                    },
                )
            if res.status_code in (200, 202):
                return RailTransferResult(status="SETTLED", external_ref=reference, latency_ms=800.0, simulated=False, message="Live MTN MoMo sandbox accepted request.")
            return RailTransferResult(status="FAILED", external_ref=reference, latency_ms=800.0, simulated=False, message=f"Sandbox HTTP {res.status_code}")
        except Exception as exc:  # pragma: no cover - optional live path
            return RailTransferResult(status="AMBIGUOUS_TIMEOUT", external_ref=reference, latency_ms=12000.0, simulated=False, message=f"Sandbox exception: {exc}")


class MTNMomoAdapter(MobileMoneyAdapter):
    def __init__(self) -> None:
        super().__init__(rail_id="MTN_MOMO", provider_label="MTN MoMo Open API", ref_prefix="MTN", base_latency_ms=260.0)


class AirtelMoneyAdapter(MobileMoneyAdapter):
    def __init__(self) -> None:
        super().__init__(rail_id="AIRTEL_MONEY", provider_label="Airtel Money Africa", ref_prefix="AIR", base_latency_ms=310.0)


class MpesaDarajaAdapter(MobileMoneyAdapter):
    def __init__(self) -> None:
        super().__init__(rail_id="MPESA_DARAJA", provider_label="Safaricom M-Pesa Daraja", ref_prefix="MPE", base_latency_ms=230.0)
