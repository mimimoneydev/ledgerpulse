"""Commercial Banking (Stanbic RTGS/EFT) and NGN (Flutterwave primary + Paystack failover) rail adapters."""
from __future__ import annotations

import os

import asyncio
import time
import uuid
from typing import Any

import httpx

from ..config import settings
from ..resilience.circuit_breaker import circuit_breakers
from ..runtime import clock
from .base import PaymentRailAdapter, RailTransferResult


class StanbicRtgAdapter(PaymentRailAdapter):
    rail_id = "STANBIC_RTGS"
    provider_label = "Stanbic Bank Uganda RTGS/EFT"

    async def transfer(
        self, *, from_account_id: str, to_account_id: str, amount: float, currency: str,
        reference: str, metadata: dict | None = None,
    ) -> RailTransferResult:
        start = time.perf_counter()
        await asyncio.sleep(0.12)
        latency = (time.perf_counter() - start) * 1000
        clock_info = clock.info()

        if clock_info["weekend_freeze_active"]:
            circuit_breakers.record_failure(self.rail_id, "WEEKEND_SETTLEMENT_FREEZE", latency)
            return RailTransferResult(
                status="REJECTED_FROZEN", external_ref=reference, latency_ms=round(latency, 2), simulated=True,
                message=f"Stanbic RTGS closed: {clock_info['display']} ({clock_info['bank_status']}). Value date rolls to {clock_info['next_value_date_label']}.",
            )
        if clock_info.get("daily_cutoff_active"):
            circuit_breakers.record_failure(self.rail_id, "DAILY_RTGS_CUTOFF_PASSED", latency)
            return RailTransferResult(
                status="REJECTED_FROZEN", external_ref=reference, latency_ms=round(latency, 2), simulated=True,
                message=f"Stanbic daily 17:00 EAT cutoff passed ({clock_info['display']}). Value date rolls to {clock_info['next_value_date_label']}.",
            )
        if clock_info["cutoff_imminent"] and not (metadata or {}).get("force_bank"):
            circuit_breakers.record_failure(self.rail_id, "BANK_CUTOFF_WINDOW_QUEUED", latency)
            return RailTransferResult(
                status="AMBIGUOUS_TIMEOUT", external_ref=reference, latency_ms=round(latency, 2), simulated=True,
                message=f"RTGS submitted inside bank cutoff window ({clock_info['bank_status']}); confirmation deferred to value date.",
            )
        circuit_breakers.record_success(self.rail_id, latency)
        return RailTransferResult(
            status="SETTLED", external_ref=reference, latency_ms=round(latency, 2),
            fee_amount=round(max(1500.0, amount * 0.0004), 2), simulated=True,
            message=f"RTGS credit confirmed via Stanbic corporate banking simulator ({clock_info['display']}).",
            raw={"bank_reference": reference, "value_date": clock_info["iso"][:10], "simulated": True},
        )


class FlutterwaveNgnAdapter(PaymentRailAdapter):
    """NGN adapter: Flutterwave v3 /transfers primary with REAL Paystack failover on timeout/5xx/rejection."""
    rail_id = "FLUTTERWAVE_NG"
    provider_label = "Flutterwave NGN (Paystack failover)"

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None, poll_timeout_s: float = 8.0) -> None:
        self.transport = transport
        self.poll_timeout_s = poll_timeout_s

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=10.0, transport=self.transport)

    def _live_ready(self) -> bool:
        import os
        enabled = settings.USE_LIVE_SANDBOX or os.getenv("USE_LIVE_SANDBOX", "").lower() == "true"
        return bool(enabled and (settings.FLUTTERWAVE_SECRET_KEY or settings.PAYSTACK_SECRET_KEY))

    async def transfer(
        self, *, from_account_id: str, to_account_id: str, amount: float, currency: str,
        reference: str, metadata: dict | None = None,
    ) -> RailTransferResult:
        if self._live_ready():
            return await self._live_transfer_with_failover(amount, currency, reference, metadata or {})

        start = time.perf_counter()
        await asyncio.sleep(0.15)
        latency = (time.perf_counter() - start) * 1000
        if not circuit_breakers.can_execute(self.rail_id):
            return RailTransferResult(status="FAILED", external_ref=reference, latency_ms=round(latency, 2), message="NGN circuit breaker OPEN.")
        circuit_breakers.record_success(self.rail_id, latency)
        return RailTransferResult(
            status="SETTLED", external_ref=reference, latency_ms=round(latency, 2),
            fee_amount=round(min(amount * 0.01, 2000.0), 2), simulated=True,
            message="Flutterwave NIP instant transfer settled in simulator (Paystack failover circuit healthy).",
            raw={"simulated": True, "primary": "FLUTTERWAVE_SIM"},
        )

    async def _live_transfer_with_failover(self, amount: float, currency: str, reference: str, metadata: dict[str, Any]) -> RailTransferResult:
        t0 = time.perf_counter()
        primary_error = ""
        flw_tried = bool(settings.FLUTTERWAVE_SECRET_KEY)
        async with self._client() as client:
            if flw_tried:
                try:
                    fw_ref = str(uuid.uuid4())
                    r = await client.post(
                        f"{settings.FLUTTERWAVE_BASE_URL.rstrip('/')}/transfers",
                        headers={"Authorization": f"Bearer {settings.FLUTTERWAVE_SECRET_KEY}", "Content-Type": "application/json"},
                        json={
                            "account_bank": settings.FLUTTERWAVE_BANK_CODE,
                            "account_number": settings.FLUTTERWAVE_ACCOUNT_NUMBER,
                            "amount": amount, "currency": currency,
                            "narration": f"LP Treasury {reference}"[:80],
                            "reference": fw_ref,
                        },
                    )
                    body = r.json() if r.content else {}
                    data = body.get("data") or {}
                    if r.status_code == 200 and body.get("status") == "success":
                        tx_id = data.get("id")
                        status_str = str(data.get("status", "PENDING")).upper()
                        if status_str == "SUCCESSFUL":
                            circuit_breakers.record_success(self.rail_id, (time.perf_counter() - t0) * 1000)
                            return RailTransferResult(
                                status="SETTLED", external_ref=reference, latency_ms=round((time.perf_counter() - t0) * 1000, 2),
                                simulated=False, fee_amount=round(min(amount * 0.01, 2000.0), 2),
                                message=f"Live Flutterwave transfer #{tx_id} SUCCESSFUL (ref {fw_ref[:8]}…).",
                                raw={"provider": "FLUTTERWAVE", "transfer_id": tx_id, "reference": fw_ref, "failover_used": False, "simulated": False},
                            )
                        if status_str not in ("FAILED", "ERROR"):
                            return RailTransferResult(
                                status="AMBIGUOUS_TIMEOUT", external_ref=reference, latency_ms=round((time.perf_counter() - t0) * 1000, 2),
                                simulated=False, message=f"Flutterwave transfer #{tx_id} status {status_str} — held in suspense pending webhook confirmation.",
                                raw={"provider": "FLUTTERWAVE", "transfer_id": tx_id, "status": status_str, "failover_used": False, "simulated": False},
                            )
                        primary_error = f"Flutterwave returned status {status_str}"
                    else:
                        primary_error = f"Flutterwave HTTP {r.status_code}: {str(body)[:120]}"
                except Exception as exc:
                    # Timeout / connection error on primary -> trigger real Paystack failover immediately
                    primary_error = f"{type(exc).__name__}: {str(exc)[:120]}"

            if settings.PAYSTACK_SECRET_KEY:
                ps_res = await self._paystack_transfer(client, amount, reference, primary_error)
                if ps_res.status == "SETTLED":
                    circuit_breakers.record_success(self.rail_id, (time.perf_counter() - t0) * 1000)
                return ps_res

            circuit_breakers.record_failure(self.rail_id, "FLW_AND_NO_PAYSTACK", (time.perf_counter() - t0) * 1000)
            return RailTransferResult(
                status="AMBIGUOUS_TIMEOUT", external_ref=reference, latency_ms=round((time.perf_counter() - t0) * 1000, 2),
                simulated=False, message=f"Flutterwave transfer failed ({primary_error}) and no PAYSTACK_SECRET_KEY configured — held safely for review.",
                raw={"primary_error": primary_error, "simulated": False},
            )

    async def _paystack_transfer(self, client: httpx.AsyncClient, amount: float, reference: str, primary_error: str) -> RailTransferResult:
        t0 = time.perf_counter()
        headers = {"Authorization": f"Bearer {settings.PAYSTACK_SECRET_KEY}", "Content-Type": "application/json"}
        base = settings.PAYSTACK_BASE_URL.rstrip("/")
        try:
            recipient_code = settings.PAYSTACK_RECIPIENT_CODE
            if not recipient_code:
                rec = await client.post(f"{base}/transferrecipient", headers=headers, json={
                    "type": settings.PAYSTACK_RECIPIENT_TYPE, "name": "LedgerPulse Treasury Float",
                    "account_number": settings.FLUTTERWAVE_ACCOUNT_NUMBER,
                    "bank_code": settings.PAYSTACK_BANK_CODE, "currency": settings.PAYSTACK_CURRENCY,
                })
                rec_body = rec.json() if rec.content else {}
                if rec.status_code not in (200, 201) or not rec_body.get("status"):
                    return RailTransferResult(
                        status="FAILED", external_ref=reference, latency_ms=round((time.perf_counter() - t0) * 1000, 2), simulated=False,
                        message=f"Flutterwave failed ({primary_error}); Paystack recipient creation failed ({rec.status_code}).",
                        raw={"primary_error": primary_error, "paystack_stage": "recipient", "response": rec_body, "simulated": False},
                    )
                recipient_code = rec_body["data"]["recipient_code"]

            # Paystack amounts are in the currency subunit (100 kobo = 1 NGN, 100 cents = 1 KES)
            tr = await client.post(f"{base}/transfer", headers=headers, json={
                "source": "balance", "amount": int(round(amount * 100)),
                "currency": settings.PAYSTACK_CURRENCY,
                "reason": reference[:100], "reference": f"PS-{reference}-{uuid.uuid4().hex[:6]}",
                "recipient": recipient_code,
            })
            tb = tr.json() if tr.content else {}
            data = tb.get("data") or {}
            if tr.status_code in (200, 201) and tb.get("status") and data.get("status") in ("success", "pending", "processing", "otp"):
                transfer_code = data.get("transfer_code")
                status_str = data.get("status")
                # Accounts with "Confirm Transfers with OTP" enabled return status=otp; finalize when an OTP is supplied
                otp = os.getenv("PAYSTACK_TRANSFER_OTP", "").strip()
                if status_str == "otp" and otp and transfer_code:
                    fin = await client.post(f"{base}/transfer/finalize_transfer", headers=headers, json={"transfer_code": transfer_code, "otp": otp})
                    fin_body = fin.json() if fin.content else {}
                    fin_data = fin_body.get("data") or {}
                    if fin.status_code == 200 and fin_body.get("status"):
                        status_str = fin_data.get("status") or "success"
                        if status_str == "success":
                            data = fin_data
                        tb["finalize"] = fin_body
                    else:
                        tb["finalize_error"] = fin_body
                is_done = status_str == "success"
                if not is_done and status_str == "otp":
                    circuit_breakers.record_failure(self.rail_id, "PAYSTACK_TRANSFER_OTP_REQUIRED", 0.0)
                    return RailTransferResult(
                        status="AMBIGUOUS_TIMEOUT", external_ref=reference, latency_ms=round((time.perf_counter() - t0) * 1000, 2),
                        simulated=False,
                        message=f"Flutterwave failed ({primary_error}) -> Paystack transfer created but awaiting OTP confirmation (transfer_code {transfer_code}); set PAYSTACK_TRANSFER_OTP or disable transfer OTP in the dashboard.",
                        raw={"provider": "PAYSTACK", "failover_used": True, "primary_error": primary_error, "transfer_code": transfer_code, "status": status_str, "otp_required": True, "simulated": False},
                    )
                return RailTransferResult(
                    status="SETTLED" if is_done else "AMBIGUOUS_TIMEOUT",
                    external_ref=reference, latency_ms=round((time.perf_counter() - t0) * 1000, 2),
                    simulated=False, message=f"Flutterwave failed ({primary_error}) -> REAL Paystack failover {'SUCCESS' if is_done else 'PENDING'} (ref {data.get('transfer_code') or data.get('reference')}).",
                    raw={"provider": "PAYSTACK", "failover_used": True, "primary_error": primary_error, "transfer_code": transfer_code, "status": status_str, "simulated": False},
                )
            circuit_breakers.record_failure(self.rail_id, "PAYSTACK_TRANSFER_FAILED", 0.0)
            return RailTransferResult(
                status="FAILED", external_ref=reference, latency_ms=round((time.perf_counter() - t0) * 1000, 2), simulated=False,
                message=f"Both Flutterwave ({primary_error}) and Paystack failover ({str(tb)[:100]}) failed — no funds assumed moved.",
                raw={"provider": "PAYSTACK", "failover_used": True, "response": tb, "simulated": False},
            )
        except Exception as exc:
            return RailTransferResult(
                status="AMBIGUOUS_TIMEOUT", external_ref=reference, latency_ms=round((time.perf_counter() - t0) * 1000, 2), simulated=False,
                message=f"Paystack failover network error ({type(exc).__name__}) after Flutterwave failure — held in suspense.",
                raw={"primary_error": primary_error, "paystack_error": str(exc)[:120], "simulated": False},
            )
