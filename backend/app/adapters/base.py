"""Abstract PaymentRailAdapter interface and shared result schema."""
from __future__ import annotations

import hashlib
import random
import string
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class RailTransferResult:
    status: str  # SETTLED | AMBIGUOUS_TIMEOUT | FAILED | REJECTED_FROZEN
    external_ref: str
    latency_ms: float
    fee_amount: float = 0.0
    tx_hash: str | None = None
    on_chain: bool = False
    simulated: bool = True
    message: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


def random_reference(prefix: str, length: int = 6) -> str:
    alphabet = string.ascii_uppercase + string.digits
    suffix = "".join(random.choices(alphabet, k=length))
    return f"{prefix}-{suffix}"


def deterministic_tx_hash(seed: str) -> str:
    return "0x" + hashlib.sha256(seed.encode("utf-8")).hexdigest()


class PaymentRailAdapter(ABC):
    rail_id: str = "BASE"
    provider_label: str = "Abstract Rail"
    supports_sandbox: bool = False

    @abstractmethod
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
        raise NotImplementedError

    async def health_check(self) -> dict[str, Any]:
        return {"rail": self.rail_id, "provider": self.provider_label, "mode": "SIMULATED", "healthy": True}
