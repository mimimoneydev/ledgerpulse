"""Per-rail CLOSED / OPEN / HALF_OPEN circuit breaker state machine with bounded half-open probe slots."""
from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any

from ..config import settings
from ..runtime import bus

RAILS = ["MTN_MOMO", "AIRTEL_MONEY", "MPESA_DARAJA", "STANBIC_RTGS", "EVM_VAULT", "FLUTTERWAVE_NG"]
MAX_HALF_OPEN_PROBES = 2


class CircuitBreakerRegistry:
    def __init__(self) -> None:
        self._mu = threading.RLock()
        self._rails: dict[str, dict[str, Any]] = {}
        for rail in RAILS:
            self._rails[rail] = self._fresh(rail)

    @staticmethod
    def _fresh(rail: str) -> dict[str, Any]:
        return {
            "rail": rail,
            "state": "CLOSED",
            "consecutive_failures": 0,
            "opened_at": None,
            "last_error": None,
            "last_change_at": time.time(),
            "history": deque(maxlen=40),
            "latencies": deque(maxlen=25),
            "half_open_trials": 0,
        }

    def _get(self, rail: str) -> dict[str, Any]:
        if rail not in self._rails:
            self._rails[rail] = self._fresh(rail)
        return self._rails[rail]

    def _refresh_state(self, r: dict[str, Any]) -> None:
        if r["state"] == "OPEN" and r["opened_at"] is not None:
            if time.time() - r["opened_at"] >= settings.CIRCUIT_RECOVERY_SECONDS:
                r["state"] = "HALF_OPEN"
                r["half_open_trials"] = 0
                r["last_change_at"] = time.time()
                bus.publish("circuit", self._snapshot(r))

    def _snapshot(self, r: dict[str, Any]) -> dict[str, Any]:
        hist = list(r["history"])
        success_rate = round(100.0 * sum(hist) / len(hist), 1) if hist else 100.0
        lats = list(r["latencies"])
        avg_lat = round(sum(lats) / len(lats), 1) if lats else 0.0
        retry_after = 0.0
        if r["state"] == "OPEN" and r["opened_at"] is not None:
            retry_after = round(max(0.0, settings.CIRCUIT_RECOVERY_SECONDS - (time.time() - r["opened_at"])), 1)
        return {
            "rail": r["rail"],
            "state": r["state"],
            "failure_count": r["consecutive_failures"],
            "success_rate_pct": success_rate,
            "avg_latency_ms": avg_lat,
            "last_error": r["last_error"],
            "retry_after_seconds": retry_after,
            "requests_sampled": len(hist),
        }

    def _snapshot_locked(self, r: dict[str, Any]) -> dict[str, Any]:
        self._refresh_state(r)
        return self._snapshot(r)

    def can_execute(self, rail: str) -> bool:
        """Pure read-only check (safe to call multiple times per request)."""
        with self._mu:
            r = self._get(rail)
            self._refresh_state(r)
            if r["state"] == "OPEN":
                return False
            if r["state"] == "HALF_OPEN" and r["half_open_trials"] >= MAX_HALF_OPEN_PROBES:
                return False
            return True

    def begin_request(self, rail: str) -> bool:
        """Claim permission to dispatch one call; atomically consumes a HALF_OPEN probe slot when half-open."""
        with self._mu:
            r = self._get(rail)
            self._refresh_state(r)
            if r["state"] == "OPEN":
                return False
            if r["state"] == "HALF_OPEN":
                if r["half_open_trials"] >= MAX_HALF_OPEN_PROBES:
                    return False
                r["half_open_trials"] += 1
            return True

    def record_success(self, rail: str, latency_ms: float = 0.0) -> dict[str, Any]:
        with self._mu:
            r = self._get(rail)
            changed = r["state"] != "CLOSED"
            r["state"] = "CLOSED"
            r["consecutive_failures"] = 0
            r["opened_at"] = None
            r["half_open_trials"] = 0
            r["last_error"] = None
            r["history"].append(1)
            if latency_ms > 0:
                r["latencies"].append(latency_ms)
            snap = self._snapshot(r)
            if changed:
                r["last_change_at"] = time.time()
                bus.publish("circuit", snap)
            return snap

    def record_failure(self, rail: str, reason: str, latency_ms: float = 0.0, force_open: bool = False) -> dict[str, Any]:
        with self._mu:
            r = self._get(rail)
            was_half_open = r["state"] == "HALF_OPEN"
            r["consecutive_failures"] += 1
            r["last_error"] = reason
            r["history"].append(0)
            if latency_ms > 0:
                r["latencies"].append(latency_ms)
            if force_open or was_half_open or r["consecutive_failures"] >= settings.CIRCUIT_FAILURE_THRESHOLD:
                r["state"] = "OPEN"
                r["opened_at"] = time.time()
                r["half_open_trials"] = 0
                r["last_change_at"] = time.time()
            snap = self._snapshot(r)
            bus.publish("circuit", snap)
            return snap

    def trip_open(self, rail: str, reason: str) -> dict[str, Any]:
        with self._mu:
            r = self._get(rail)
            r["state"] = "OPEN"
            r["opened_at"] = time.time()
            r["half_open_trials"] = 0
            r["consecutive_failures"] = max(r["consecutive_failures"], settings.CIRCUIT_FAILURE_THRESHOLD)
            r["last_error"] = reason
            r["last_change_at"] = time.time()
            snap = self._snapshot(r)
            bus.publish("circuit", snap)
            return snap

    def reset(self, rail: str | None = None) -> None:
        with self._mu:
            targets = [rail] if rail else list(self._rails.keys())
            for target in targets:
                self._rails[target] = self._fresh(target)
                bus.publish("circuit", self._snapshot(self._rails[target]))

    def get_all(self) -> list[dict[str, Any]]:
        with self._mu:
            return [self._snapshot_locked(r) for r in self._rails.values()]

    def get(self, rail: str) -> dict[str, Any]:
        with self._mu:
            return self._snapshot_locked(self._get(rail))


circuit_breakers = CircuitBreakerRegistry()
