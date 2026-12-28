"""Commercial Banking (Stanbic RTGS/EFT) and NGN (Flutterwave / Paystack) rail adapters."""
from __future__ import annotations

import asyncio
import time

from ..resilience.circuit_breaker import circuit_breakers
from ..runtime import clock
from .base import PaymentRailAdapter, RailTransferResult


class StanbicRtgAdapter(PaymentRailAdapter):
    rail_id = "STANBIC_RTGS"
    provider_label = "Stanbic Bank Uganda RTGS/EFT"

    async def transfer(
        self,
        *,
        from_account_id: str,
        to_account_id: str,
        amount: float,
        currency: str,
        reference: str,
        metadata: dict | None = None,
    ) -> RailTransferResult:
        start = time.perf_counter()
        await asyncio.sleep(0.12)
        latency = (time.perf_counter() - start) * 1000
        clock_info = clock.info()

        if clock_info["weekend_freeze_active"]:
            circuit_breakers.record_failure(self.rail_id, "WEEKEND_SETTLEMENT_FREEZE", latency)
            return RailTransferResult(
                status="REJECTED_FROZEN",
                external_ref=reference,
                latency_ms=round(latency, 2),
                message=f"Stanbic RTGS closed: {clock_info['display']} ({clock_info['bank_status']}). Value date rolls to {clock_info['next_value_date_label']}.",
            )
        if clock_info.get("daily_cutoff_active"):
            circuit_breakers.record_failure(self.rail_id, "DAILY_RTGS_CUTOFF_PASSED", latency)
            return RailTransferResult(
                status="REJECTED_FROZEN",
                external_ref=reference,
                latency_ms=round(latency, 2),
                message=f"Stanbic daily 17:00 EAT cutoff passed ({clock_info['display']}). Value date rolls to {clock_info['next_value_date_label']}.",
            )

        if clock_info["cutoff_imminent"] and not (metadata or {}).get("force_bank"):
            circuit_breakers.record_failure(self.rail_id, "BANK_CUTOFF_WINDOW_QUEUED", latency)
            return RailTransferResult(
                status="AMBIGUOUS_TIMEOUT",
                external_ref=reference,
                latency_ms=round(latency, 2),
                message=f"RTGS submitted inside bank cutoff window ({clock_info['bank_status']}); confirmation deferred to value date.",
            )

        circuit_breakers.record_success(self.rail_id, latency)
        return RailTransferResult(
            status="SETTLED",
            external_ref=reference,
            latency_ms=round(latency, 2),
            fee_amount=round(max(1500.0, amount * 0.0004), 2),
            message=f"RTGS credit confirmed via Stanbic corporate banking ({clock_info['display']}).",
            raw={"bank_reference": reference, "value_date": clock_info["iso"][:10]},
        )


class FlutterwaveNgnAdapter(PaymentRailAdapter):
    rail_id = "FLUTTERWAVE_NG"
    provider_label = "Flutterwave NGN (Paystack failover)"

    async def transfer(
        self,
        *,
        from_account_id: str,
        to_account_id: str,
        amount: float,
        currency: str,
        reference: str,
        metadata: dict | None = None,
    ) -> RailTransferResult:
        start = time.perf_counter()
        await asyncio.sleep(0.15)
        latency = (time.perf_counter() - start) * 1000
        if not circuit_breakers.can_execute(self.rail_id):
            return RailTransferResult(status="FAILED", external_ref=reference, latency_ms=round(latency, 2), message="NGN circuit breaker OPEN.")
        circuit_breakers.record_success(self.rail_id, latency)
        return RailTransferResult(
            status="SETTLED",
            external_ref=reference,
            latency_ms=round(latency, 2),
            fee_amount=round(min(amount * 0.01, 2000.0), 2),
            message="Flutterwave NIP instant transfer settled (Paystack failover healthy).",
        )
