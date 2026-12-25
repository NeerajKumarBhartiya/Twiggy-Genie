"""Accelerated order simulation. Callers supply authoritative database times."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

Status = Literal[
    "PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"
]
# Demo time is independent of the estimated real-world delivery time.
STAGES: tuple[tuple[int, Status], ...] = (
    (0, "PLACED"),
    (15, "ACCEPTED"),
    (60, "PREPARING"),
    (120, "OUT_FOR_DELIVERY"),
    (180, "DELIVERED"),
)


@dataclass(frozen=True)
class Progress:
    status: Status
    cancellable: bool
    next_change_at: datetime | None


def utc(value: datetime) -> datetime:
    if value.utcoffset() is None:
        raise ValueError("Timezone required")
    return value.astimezone(UTC)


def progress(
    placed_at: datetime, now: datetime, *, cancelled_at: datetime | None = None
) -> Progress:
    start = utc(placed_at)
    current = utc(now)
    if current < start:
        raise ValueError("Observation precedes placement")
    if cancelled_at is not None:
        stopped = utc(cancelled_at)
        if not start <= stopped <= current:
            raise ValueError("Invalid cancellation time")
        if not progress(start, stopped).cancellable:
            raise ValueError("Cancellation window closed")
        return Progress("CANCELLED", False, None)
    status: Status = "PLACED"
    for seconds, phase in STAGES:
        boundary = start + timedelta(seconds=seconds)
        if current < boundary:
            return Progress(status, status in {"PLACED", "ACCEPTED"}, boundary)
        status = phase
    return Progress(status, False, None)


def rank_choices(quotes):
    """Count each dish once per order. Newest first breaks ties on equal counts."""
    counts = {}
    for quote in quotes:
        seen = set()
        for delivery in quote.deliveries:
            for item in delivery.items:
                key = (delivery.restaurant_id, item.dish_id)
                if key not in seen:
                    counts[key] = counts.get(key, 0) + 1
                    seen.add(key)
    return sorted(counts, key=counts.get, reverse=True)[:3]
