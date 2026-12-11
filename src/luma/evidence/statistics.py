"""Series statistics, freshness and baseline comparison.

Missing samples are counted, never treated as zero. A baseline delta is only computed when both
windows have samples and the baseline mean is not zero.
"""

import math
from collections.abc import Sequence
from datetime import datetime, timedelta

from luma.connectors import DataPoint
from luma.domain import EvidenceStatistics


def _p95(values: Sequence[float]) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(0.95 * len(ordered)) - 1)]


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 6)


def compute(
    points: Sequence[DataPoint],
    *,
    window_end: datetime,
    stale_after: timedelta,
    baseline: Sequence[DataPoint] = (),
) -> EvidenceStatistics:
    samples = [(point.at, point.value) for point in points if point.value is not None]
    values = [value for _, value in samples]
    last_at = samples[-1][0] if samples else None
    stale = last_at is None or window_end - last_at > stale_after

    baseline_values = [point.value for point in baseline if point.value is not None]
    baseline_mean = sum(baseline_values) / len(baseline_values) if baseline_values else None
    mean = sum(values) / len(values) if values else None
    delta_pct = None
    if mean is not None and baseline_mean not in (None, 0.0):
        assert baseline_mean is not None
        delta_pct = (mean - baseline_mean) / abs(baseline_mean) * 100

    return EvidenceStatistics(
        points=len(points),
        samples=len(values),
        missing=len(points) - len(values),
        minimum=_round(min(values)) if values else None,
        maximum=_round(max(values)) if values else None,
        mean=_round(mean),
        p95=_round(_p95(values)) if values else None,
        last=_round(values[-1]) if values else None,
        last_sample_at=last_at,
        stale=stale,
        baseline_mean=_round(baseline_mean),
        baseline_delta_pct=_round(delta_pct),
        sparkline=sparkline(points),
    )


SPARKLINE_BUCKETS = 48


def sparkline(
    points: Sequence[DataPoint], buckets: int = SPARKLINE_BUCKETS
) -> tuple[float | None, ...]:
    """Split the series into at most ``buckets`` contiguous groups and keep each group's mean.

    A group without samples stays ``None``: a gap is shown as a gap, never as zero.
    """
    if not points:
        return ()
    count = min(buckets, len(points))
    shape: list[float | None] = []
    for index in range(count):
        chunk = points[index * len(points) // count : (index + 1) * len(points) // count]
        values = [point.value for point in chunk if point.value is not None]
        shape.append(_round(sum(values) / len(values)) if values else None)
    return tuple(shape)


def coverage(statistics: EvidenceStatistics) -> float:
    return statistics.samples / statistics.points if statistics.points else 0.0
