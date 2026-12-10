"""SLO arithmetic and multiwindow, multi-burn-rate alert evaluation (Google SRE workbook).

Pure functions: no I/O, no clock. Missing data is never treated as good or bad; windows without
valid events are reported as such.
"""

from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta


@dataclass(frozen=True, slots=True)
class BurnRateWindow:
    long: timedelta
    short: timedelta
    factor: float
    severity: str  # "page" or "ticket"

    @property
    def budget_consumed(self) -> float:
        """Fraction of a 30-day budget burned if this alert fires at its threshold."""
        return self.factor * self.long / timedelta(days=30)


# Workbook defaults for a 30-day window: 2% in 1h, 5% in 6h (page); 10% in 3d (ticket).
DEFAULT_WINDOWS: tuple[BurnRateWindow, ...] = (
    BurnRateWindow(timedelta(hours=1), timedelta(minutes=5), 14.4, "page"),
    BurnRateWindow(timedelta(hours=6), timedelta(minutes=30), 6.0, "page"),
    BurnRateWindow(timedelta(days=3), timedelta(hours=6), 1.0, "ticket"),
)


def error_budget(target: float) -> float:
    if not 0 < target < 1:
        raise ValueError("target must be between 0 and 1 (exclusive)")
    return 1 - target


def allowed_bad_minutes(target: float, window: timedelta) -> float:
    return error_budget(target) * window / timedelta(minutes=1)


def burn_rate(good: float, total: float, target: float) -> float | None:
    if total <= 0:
        return None
    return ((total - good) / total) / error_budget(target)


@dataclass(frozen=True, slots=True)
class Sample:
    at: datetime
    good: float
    total: float


@dataclass(frozen=True, slots=True)
class Firing:
    at: datetime
    severity: str
    factor: float
    long_burn: float
    short_burn: float


@dataclass(frozen=True, slots=True)
class Backtest:
    sli: float | None
    target: float
    budget_remaining: float | None  # fraction of the window's budget still left, may go negative
    bad_events: float
    valid_events: float
    firings: tuple[Firing, ...]
    first_page: datetime | None
    samples_without_data: int


class _Prefix:
    """Prefix sums so every window sum costs O(log n)."""

    def __init__(self, samples: Sequence[Sample]) -> None:
        self.times = [s.at for s in samples]
        self.good = [0.0]
        self.total = [0.0]
        for sample in samples:
            self.good.append(self.good[-1] + sample.good)
            self.total.append(self.total[-1] + sample.total)

    def window(self, end_index: int, span: timedelta) -> tuple[float, float]:
        start = bisect_right(self.times, self.times[end_index] - span, hi=end_index)
        return (
            self.good[end_index + 1] - self.good[start],
            self.total[end_index + 1] - self.total[start],
        )


def backtest(
    samples: Sequence[Sample],
    target: float,
    windows: Sequence[BurnRateWindow] = DEFAULT_WINDOWS,
) -> Backtest:
    """Replay samples (sorted, one per step) and report SLI, budget and when alerts fire."""
    ordered = sorted(samples, key=lambda s: s.at)
    for sample in ordered:
        if sample.good < 0 or sample.total < 0 or sample.good > sample.total:
            raise ValueError("each sample needs 0 <= good <= total")
    budget = error_budget(target)
    total = sum(s.total for s in ordered)
    good = sum(s.good for s in ordered)
    firings: list[Firing] = []
    active: set[float] = set()
    prefix = _Prefix(ordered)
    for index, sample in enumerate(ordered):
        for window in windows:
            long_good, long_total = prefix.window(index, window.long)
            short_good, short_total = prefix.window(index, window.short)
            long_burn = burn_rate(long_good, long_total, target)
            short_burn = burn_rate(short_good, short_total, target)
            firing = (
                long_burn is not None
                and short_burn is not None
                and long_burn > window.factor
                and short_burn > window.factor
            )
            if firing and window.factor not in active:
                firings.append(
                    Firing(
                        sample.at, window.severity, window.factor, long_burn or 0, short_burn or 0
                    )
                )
                active.add(window.factor)
            elif not firing:
                active.discard(window.factor)
    bad = total - good
    return Backtest(
        sli=good / total if total else None,
        target=target,
        budget_remaining=(1 - (bad / total) / budget) if total else None,
        bad_events=bad,
        valid_events=total,
        firings=tuple(firings),
        first_page=next((f.at for f in firings if f.severity == "page"), None),
        samples_without_data=sum(1 for s in ordered if s.total == 0),
    )
