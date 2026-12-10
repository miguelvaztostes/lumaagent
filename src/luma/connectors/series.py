"""Time-series helpers shared by connectors."""

import math
from collections.abc import Sequence
from datetime import UTC, datetime

from luma.connectors.contracts import MAX_POINTS, Aggregation, DataPoint


def _epoch(value: datetime) -> int:
    return int(value.timestamp())


def _aggregate(values: Sequence[float], aggregation: Aggregation) -> float:
    if aggregation is Aggregation.MIN:
        return min(values)
    if aggregation is Aggregation.MAX:
        return max(values)
    if aggregation is Aggregation.LAST:
        return values[-1]
    if aggregation is Aggregation.P95:
        ordered = sorted(values)
        return ordered[max(0, math.ceil(0.95 * len(ordered)) - 1)]
    return sum(values) / len(values)


def bucketize(
    samples: Sequence[tuple[int, float]],
    start: datetime,
    end: datetime,
    step_seconds: int,
    aggregation: Aggregation,
) -> tuple[tuple[DataPoint, ...], bool]:
    """Group (epoch, value) samples into fixed buckets. Returns (points, truncated)."""
    start_epoch = _epoch(start)
    buckets = max(1, math.ceil((_epoch(end) - start_epoch) / step_seconds))
    truncated = buckets > MAX_POINTS
    buckets = min(buckets, MAX_POINTS)
    grouped: list[list[float]] = [[] for _ in range(buckets)]
    for clock, value in samples:
        index = (clock - start_epoch) // step_seconds
        if 0 <= index < buckets:
            grouped[index].append(value)
    points = tuple(
        DataPoint(
            at=datetime.fromtimestamp(start_epoch + index * step_seconds, tz=UTC),
            value=_aggregate(values, aggregation) if values else None,
        )
        for index, values in enumerate(grouped)
    )
    return points, truncated
