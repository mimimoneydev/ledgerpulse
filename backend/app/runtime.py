"""Shared in-memory runtime: simulated EAT clock, chaos toggles, and SSE event bus."""
from __future__ import annotations

import asyncio
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Any

from .config import EAT_OFFSET_HOURS

EAT_TZ = timezone(timedelta(hours=EAT_OFFSET_HOURS))


import time as _time


class SimulationClock:
    """Supports deterministic day/time overrides that tick forward in real time."""

    def __init__(self) -> None:
        self._override: datetime | None = None
        self._override_real_start: float = 0.0
        self._label: str = "LIVE_EAT"

    def now(self) -> datetime:
        if self._override is not None:
            return self._override + timedelta(seconds=_time.monotonic() - self._override_real_start)
        return datetime.now(tz=EAT_TZ)

    def set_override(self, dt: datetime, label: str) -> None:
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=EAT_TZ)
        self._override = dt.astimezone(EAT_TZ)
        self._override_real_start = _time.monotonic()
        self._label = label

    def clear(self) -> None:
        self._override = None
        self._label = "LIVE_EAT"

    def info(self) -> dict[str, Any]:
        now = self.now()
        weekday = now.strftime("%A")
        minutes = now.hour * 60 + now.minute
        cutoff_minutes = 17 * 60

        is_weekend_day = now.weekday() in (5, 6)
        friday_after_cutoff = now.weekday() == 4 and minutes >= cutoff_minutes
        monday_before_open = now.weekday() == 0 and minutes < 6 * 60
        weekend_frozen = is_weekend_day or friday_after_cutoff or monday_before_open

        # Mon-Thu post-17:00 daily cutoff rolls to NEXT business day (not a 63h weekend freeze)
        daily_cutoff_active = (not weekend_frozen) and now.weekday() < 5 and minutes >= cutoff_minutes

        days_to_friday = (4 - now.weekday()) % 7
        friday_cutoff = (now + timedelta(days=days_to_friday)).replace(hour=17, minute=0, second=0, microsecond=0)
        seconds_to_friday_cutoff = int((friday_cutoff - now).total_seconds())
        if seconds_to_friday_cutoff < 0 and not friday_after_cutoff:
            seconds_to_friday_cutoff += 7 * 86400

        # Daily 17:00 cutoff for Mon-Thu (non-weekend-freeze)
        today_17 = now.replace(hour=17, minute=0, second=0, microsecond=0)
        seconds_to_daily_cutoff = max(0, int((today_17 - now).total_seconds()))
        cutoff_imminent = (not weekend_frozen) and now.weekday() == 4 and 0 <= seconds_to_friday_cutoff <= 3600
        daily_cutoff_imminent = (not weekend_frozen and not daily_cutoff_active and now.weekday() < 5 and 0 <= seconds_to_daily_cutoff <= 3600)

        if weekend_frozen:
            next_open_label = "Monday 06:00 EAT" if not monday_before_open else "today 06:00 EAT"
            bank_status = "FROZEN (Weekend/Cutoff)"
        elif daily_cutoff_active:
            next_day = (now + timedelta(days=1)).strftime("%A")
            next_open_label = f"{next_day} 06:00 EAT"
            bank_status = f"DAILY CUTOFF PASSED (Next value date: {next_day} 06:00 EAT)"
        else:
            next_open_label = "Same-day RTGS settlement"
            bank_status = "CLOSING SOON (<60m)" if (cutoff_imminent or daily_cutoff_imminent) else "OPEN"

        return {
            "iso": now.isoformat(),
            "display": now.strftime("%a %d %b %Y, %H:%M:%S") + " EAT",
            "weekday": weekday,
            "day_of_week": now.weekday(),
            "mode": self._label,
            "is_simulated": self._override is not None,
            "weekend_freeze_active": weekend_frozen,
            "daily_cutoff_active": daily_cutoff_active,
            "cutoff_imminent": cutoff_imminent,
            "daily_cutoff_imminent": daily_cutoff_imminent,
            "next_value_date_label": next_open_label,
            "seconds_to_weekend_cutoff": seconds_to_friday_cutoff,
            "seconds_to_daily_cutoff": seconds_to_daily_cutoff,
            "bank_status": bank_status,
        }


clock = SimulationClock()


class ChaosState:
    """Active chaos flags shared across forecast, routing, and rail adapters."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.telco_timeout_rails: set[str] = set()
        self.payout_surge_active: bool = False
        self.rogue_prompt_pending: str | None = None
        self.rogue_prompt_history: list[dict[str, Any]] = []
        self.scenarios_fired: list[str] = []

    def info(self) -> dict[str, Any]:
        return {
            "telco_timeout_rails": sorted(self.telco_timeout_rails),
            "payout_surge_active": self.payout_surge_active,
            "rogue_prompt_queued": self.rogue_prompt_pending is not None,
            "scenarios_fired": list(self.scenarios_fired[-12:]),
        }


chaos = ChaosState()


class EventBus:
    """Broadcasts real-time SSE events to all subscribed frontend clients."""

    def __init__(self, max_subscribers: int = 50) -> None:
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._max_subscribers = max_subscribers
        self.recent: deque[dict[str, Any]] = deque(maxlen=120)

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=500)
        if len(self._subscribers) >= self._max_subscribers:
            try:
                oldest = next(iter(self._subscribers))
                self._subscribers.discard(oldest)
            except StopIteration:
                pass
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(q)

    def publish(self, event_type: str, data: dict[str, Any]) -> dict[str, Any]:
        envelope = {
            "type": event_type,
            "timestamp": datetime.now(tz=timezone.utc).isoformat(),
            "data": data,
        }
        self.recent.append(envelope)
        dead: list[asyncio.Queue[dict[str, Any]]] = []
        for q in self._subscribers:
            try:
                q.put_nowait(envelope)
            except asyncio.QueueFull:
                dead.append(q)
        for q in dead:
            self._subscribers.discard(q)
        return envelope


bus = EventBus()

# Global telemetry ring buffer for Recharts liquidity chart
telemetry_series: deque[dict[str, Any]] = deque(maxlen=60)
