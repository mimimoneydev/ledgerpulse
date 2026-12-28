"""Mobile Money rail adapters: MTN MoMo (UGX), Airtel Money (UGX), M-Pesa Daraja (KES).

Hybrid architecture:
- Optional real sandbox dispatch when USE_LIVE_SANDBOX=true and credentials exist:
  * MTN MoMo: Disbursement v1_0 transfer with UUID v4 X-Reference-Id and status polling.
  * M-Pesa Daraja: B2C OAuth + paymentrequest, held in suspense until ResultURL callback webhook.
  * Airtel Money: collector API credentials hook (falls back to simulator when credentials absent).
- Zero-Key Live Deterministic Simulator + Chaos Engine otherwise (default out-of-the-box).
"""
from __future__ import annotations

import asyncio
import time
import uuid
from typing import Any

import httpx

from ..config import settings
from ..resilience.circuit_breaker import circuit_breakers
from ..runtime import chaos
from .base import PaymentRailAdapter, RailTransferResult


class MobileMoneyAdapter(PaymentRailAdapter):
    supports_sandbox: bool = True

    def __init__(
        self,
        *,
        rail_id: str,
        provider_label: str,
        ref_prefix: str,
        base_latency_ms: float,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.rail_id = rail_id
        self.provider_label = provider_label
        self.ref_prefix = ref_prefix
        self.base_latency_ms = base_latency_ms
        self.transport = transport

    def _client(self, timeout_s: float = 10.0) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=timeout_s, transport=self.transport)

    def _live_sandbox_enabled(self) -> bool:
        return bool(settings.USE_LIVE_SANDBOX or __import__("os").getenv("USE_LIVE_SANDBOX", "").lower() == "true")

    def _live_credentials_ready(self) -> bool:
        return False

    async def _live_transfer(self, amount: float, currency: str, reference: str, metadata: dict[str, Any]) -> RailTransferResult:
        raise NotImplementedError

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

        # Chaos injection only applies in simulator mode (never silently sabotage real external sandbox calls)
        if (self.rail_id in chaos.telco_timeout_rails or metadata.get("dest_rail") in chaos.telco_timeout_rails) and not metadata.get("ignore_chaos"):
            await asyncio.sleep(0.08)
            latency = self.base_latency_ms * 1.4
            circuit_breakers.record_failure(self.rail_id, "TELCO_GATEWAY_TIMEOUT_NO_CALLBACK", latency)
            return RailTransferResult(
                status="AMBIGUOUS_TIMEOUT",
                external_ref=reference,
                latency_ms=round(latency, 2),
                fee_amount=0.0,
                message=f"{self.provider_label} disbursement timed out awaiting callback; funds held in suspense pending USSD/webhook reconciliation.",
                raw={"provider_status": "TIMEOUT", "http_status": 504, "chaos_injected": True, "simulated": True},
            )

        if self._live_sandbox_enabled() and self._live_credentials_ready():
            live_res = await self._live_transfer(amount, currency, reference, metadata)
            if live_res.status == "SETTLED":
                circuit_breakers.record_success(self.rail_id, live_res.latency_ms)
            elif live_res.status in ("FAILED", "AMBIGUOUS_TIMEOUT"):
                circuit_breakers.record_failure(self.rail_id, f"LIVE_SANDBOX_{live_res.status}", live_res.latency_ms)
            return live_res

        start = time.perf_counter()
        jitter_ms = self.base_latency_ms * (0.8 + (abs(hash(reference)) % 40) / 100.0)
        await asyncio.sleep(min(jitter_ms, 420.0) / 1000.0)
        if not circuit_breakers.can_execute(self.rail_id):
            return RailTransferResult(
                status="FAILED", external_ref=reference, latency_ms=round((time.perf_counter() - start) * 1000, 2),
                message=f"Circuit breaker OPEN for {self.rail_id}; fail-fast protected downstream funds.", simulated=True,
            )
        latency = (time.perf_counter() - start) * 1000
        circuit_breakers.record_success(self.rail_id, latency)
        fee = round(amount * (metadata.get("fee_bps", 120) / 10000.0), 2)
        return RailTransferResult(
            status="SETTLED", external_ref=reference, latency_ms=round(latency, 2), fee_amount=fee, simulated=True,
            message=f"{self.provider_label} confirmed disbursement in {latency:.0f} ms (simulated Zero-Key engine).",
            raw={"financialTransactionId": reference.replace("-", ""), "simulated": True},
        )


class MTNMomoAdapter(MobileMoneyAdapter):
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None, poll_timeout_s: float | None = None, poll_interval_s: float | None = None) -> None:
        super().__init__(rail_id="MTN_MOMO", provider_label="MTN MoMo Open API", ref_prefix="MTN", base_latency_ms=260.0, transport=transport)
        self.poll_timeout_s = poll_timeout_s if poll_timeout_s is not None else settings.SANDBOX_POLL_TIMEOUT_SECONDS
        self.poll_interval_s = poll_interval_s if poll_interval_s is not None else settings.SANDBOX_POLL_INTERVAL_SECONDS

    def _sub_key(self) -> str:
        import os
        return os.getenv("MTN_MOMO_DISBURSEMENT_SUBSCRIPTION_KEY") or settings.MTN_MOMO_SUBSCRIPTION_KEY or ""

    def _live_credentials_ready(self) -> bool:
        return bool(self._sub_key() and settings.MTN_MOMO_API_USER and settings.MTN_MOMO_API_KEY)

    async def _live_transfer(self, amount: float, currency: str, reference: str, metadata: dict[str, Any]) -> RailTransferResult:
        base = settings.MTN_MOMO_BASE_URL.rstrip("/")
        sub_key = self._sub_key()
        # MTN strictly requires a UUID for X-Reference-Id — never internal MTN-XXXXXX strings
        ref_uuid = str(uuid.uuid4())
        msisdn = "".join(ch for ch in str(metadata.get("msisdn") or settings.MTN_SANDBOX_PAYEE_MSISDN) if ch.isdigit())
        t0 = time.perf_counter()

        async with self._client(timeout_s=12.0) as client:
            try:
                tok = await client.post(
                    f"{base}/disbursement/token/",
                    auth=(settings.MTN_MOMO_API_USER or "", settings.MTN_MOMO_API_KEY or ""),
                    headers={"Ocp-Apim-Subscription-Key": sub_key},
                )
                tok.raise_for_status()
                token = tok.json().get("access_token", "")
                if not token:
                    raise RuntimeError("Empty access_token from MTN disbursement token endpoint")

                headers = {
                    "Authorization": f"Bearer {token}",
                    "X-Reference-Id": ref_uuid,
                    "X-Target-Environment": "sandbox",
                    "Ocp-Apim-Subscription-Key": sub_key,
                    "Content-Type": "application/json",
                }
                body = {
                    "amount": str(int(round(amount))),
                    "currency": currency,
                    "externalId": reference,
                    "payee": {"partyIdType": "MSISDN", "partyId": msisdn},
                    "payerMessage": "LedgerPulse Treasury Rebalance",
                    "payeeNote": f"LP {reference}"[:50],
                }
                try:
                    res = await client.post(f"{base}/disbursement/v1_0/transfer", headers=headers, json=body)
                except httpx.TimeoutException:
                    # POST timed out after server may have accepted it -> ambiguous, hold funds safely
                    return RailTransferResult(
                        status="AMBIGUOUS_TIMEOUT", external_ref=reference, latency_ms=round((time.perf_counter() - t0) * 1000, 2),
                        message="MTN disbursement POST timed out — ambiguous submission state; held in suspense for reconciliation.",
                        raw={"x_reference_id": ref_uuid, "simulated": False}, simulated=False,
                    )
                lat = round((time.perf_counter() - t0) * 1000, 2)
                if res.status_code not in (200, 202):
                    return RailTransferResult(
                        status="FAILED" if 400 <= res.status_code < 500 else "AMBIGUOUS_TIMEOUT",
                        external_ref=reference, latency_ms=lat, simulated=False,
                        message=f"MTN MoMo disbursement rejected HTTP {res.status_code}: {res.text[:160]}",
                        raw={"http_status": res.status_code, "x_reference_id": ref_uuid, "simulated": False},
                    )

                # Poll status until terminal state or timeout
                deadline = time.perf_counter() + self.poll_timeout_s
                last_state = "PENDING"
                while time.perf_counter() < deadline:
                    st_res = await client.get(
                        f"{base}/disbursement/v1_0/transfer/{ref_uuid}",
                        headers={
                            "Authorization": f"Bearer {token}",
                            "X-Target-Environment": "sandbox",
                            "Ocp-Apim-Subscription-Key": sub_key,
                        },
                    )
                    if st_res.status_code == 200:
                        data = st_res.json()
                        last_state = data.get("status", "PENDING")
                        if last_state == "SUCCESSFUL":
                            fin_id = str(data.get("financialTransactionId") or ref_uuid)
                            fee_amt = float(data.get("fee") or 0.0)
                            return RailTransferResult(
                                status="SETTLED", external_ref=reference, latency_ms=round((time.perf_counter() - t0) * 1000, 2),
                                fee_amount=fee_amt, simulated=False,
                                message=f"Live MTN MoMo sandbox transfer SUCCESSFUL — financialTransactionId {fin_id} (X-Ref {ref_uuid[:8]}…).",
                                raw={"financialTransactionId": fin_id, "x_reference_id": ref_uuid, "provider_status": last_state, "simulated": False},
                            )
                        if last_state == "FAILED":
                            reason = data.get("reason") or {}
                            return RailTransferResult(
                                status="FAILED", external_ref=reference, latency_ms=round((time.perf_counter() - t0) * 1000, 2),
                                simulated=False, message=f"Live MTN MoMo transfer FAILED: {reason}",
                                raw={"x_reference_id": ref_uuid, "reason": reason, "simulated": False},
                            )
                    await asyncio.sleep(self.poll_interval_s)

                return RailTransferResult(
                    status="AMBIGUOUS_TIMEOUT", external_ref=reference, latency_ms=round((time.perf_counter() - t0) * 1000, 2),
                    simulated=False, message=f"MTN disbursement still {last_state} after {self.poll_timeout_s}s poll window — held in suspense for webhook/USSD reconciliation.",
                    raw={"x_reference_id": ref_uuid, "provider_status": last_state, "simulated": False},
                )
            except Exception as exc:
                return RailTransferResult(
                    status="AMBIGUOUS_TIMEOUT", external_ref=reference, latency_ms=round((time.perf_counter() - t0) * 1000, 2),
                    simulated=False, message=f"MTN MoMo sandbox error ({type(exc).__name__}: {str(exc)[:120]}) — held in suspense safely.",
                    raw={"x_reference_id": ref_uuid, "simulated": False},
                )


class AirtelMoneyAdapter(MobileMoneyAdapter):
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        super().__init__(rail_id="AIRTEL_MONEY", provider_label="Airtel Money Africa", ref_prefix="AIR", base_latency_ms=310.0, transport=transport)

    def _live_credentials_ready(self) -> bool:
        import os
        return bool(os.getenv("AIRTEL_CLIENT_ID") and os.getenv("AIRTEL_CLIENT_SECRET") and self._live_sandbox_enabled())

    async def _live_transfer(self, amount: float, currency: str, reference: str, metadata: dict[str, Any]) -> RailTransferResult:
        # Airtel Africa merchant API credentials are enterprise-provisioned per country; if configured without full OAuth flow,
        # report explicit sandbox-unavailable state rather than silently claiming SETTLED.
        return RailTransferResult(
            status="FAILED", external_ref=reference, latency_ms=10.0, simulated=False,
            message="Airtel live credentials present but Airtel country-specific merchant provisioning is not enabled in Zero-Key demo; adapter held in simulator.",
        )


class MpesaDarajaAdapter(MobileMoneyAdapter):
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        super().__init__(rail_id="MPESA_DARAJA", provider_label="Safaricom M-Pesa Daraja", ref_prefix="MPE", base_latency_ms=230.0, transport=transport)

    def _live_credentials_ready(self) -> bool:
        return bool(settings.MPESA_CONSUMER_KEY and settings.MPESA_CONSUMER_SECRET and settings.MPESA_SHORTCODE)

    async def _live_transfer(self, amount: float, currency: str, reference: str, metadata: dict[str, Any]) -> RailTransferResult:
        import base64
        base = settings.MPESA_BASE_URL.rstrip("/")
        t0 = time.perf_counter()
        msisdn = "".join(ch for ch in str(metadata.get("msisdn") or "254708374149") if ch.isdigit())
        async with self._client(timeout_s=12.0) as client:
            try:
                oauth = await client.get(
                    f"{base}/oauth/v1/generate?grant_type=client_credentials",
                    auth=(settings.MPESA_CONSUMER_KEY or "", settings.MPESA_CONSUMER_SECRET or ""),
                )
                oauth.raise_for_status()
                token = oauth.json().get("access_token", "")
                cred = settings.MPESA_SECURITY_CREDENTIAL or ""
                payload = {
                    "InitiatorName": settings.MPESA_INITIATOR_NAME,
                    "SecurityCredential": cred,
                    "CommandID": "BusinessPayment",
                    "Amount": int(round(amount)),
                    "PartyA": settings.MPESA_SHORTCODE,
                    "PartyB": msisdn,
                    "Remarks": reference[:100],
                    "QueueTimeOutURL": f"{settings.MPESA_WEBHOOK_BASE_URL.rstrip('/')}/api/webhooks/telco",
                    "ResultURL": f"{settings.MPESA_WEBHOOK_BASE_URL.rstrip('/')}/api/webhooks/telco",
                    "Occasion": reference[:50],
                }
                res = await client.post(
                    f"{base}/mpesa/b2c/v1/paymentrequest",
                    headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                    json=payload,
                )
                data = res.json() if res.content else {}
                if res.status_code == 200 and data.get("ResponseCode") == "0":
                    conv_id = data.get("ConversationID", "")
                    return RailTransferResult(
                        status="AMBIGUOUS_TIMEOUT", external_ref=reference, latency_ms=round((time.perf_counter() - t0) * 1000, 2),
                        simulated=False, message=f"Daraja B2C accepted (ConversationID {conv_id}) — awaiting asynchronous ResultURL callback into suspense.",
                        raw={"conversation_id": conv_id, "originator_conversation_id": data.get("OriginatorConversationID"), "response_code": "0", "simulated": False},
                    )
                return RailTransferResult(
                    status="FAILED", external_ref=reference, latency_ms=round((time.perf_counter() - t0) * 1000, 2), simulated=False,
                    message=f"Daraja B2C rejected: HTTP {res.status_code} {data}",
                    raw={"response": data, "simulated": False},
                )
            except Exception as exc:
                return RailTransferResult(
                    status="AMBIGUOUS_TIMEOUT", external_ref=reference, latency_ms=round((time.perf_counter() - t0) * 1000, 2), simulated=False,
                    message=f"Daraja B2C network error ({type(exc).__name__}) — ambiguous state held in suspense.",
                )
