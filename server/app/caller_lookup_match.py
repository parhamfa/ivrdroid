"""Match tablet calls to the calls a virtual line reports, by time. Pure functions, no I/O.

A virtual line answers a caller itself and then dials the tablet, so the tablet sees the line's
number. The line's own report lists one row per call. A row names the caller, or it repeats the
line's number where the caller should be: then the report hides who called. Hidden rows still
take part in the matching, so that a tablet call which belongs to one is never handed the caller
of a neighbouring row. Every datetime passed in must be timezone-aware.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

# The tablet rings a few seconds after the call reaches the line; clocks agree within seconds.
SLACK = timedelta(seconds=15)
# Share of the tablet call that must lie inside the provider call.
MIN_COVER = 0.5
# Two candidates this close are indistinguishable.
TIE_COVER = 0.2
TIE_END_SECONDS = 5.0


@dataclass(frozen=True)
class ProviderRow:
    id: str
    line: str | None  # the account's own number the call arrived on, when the row says so
    from_number: str | None
    to_number: str | None
    start: datetime
    end: datetime


@dataclass(frozen=True)
class ProviderCall:
    id: str
    origin: str | None  # None: the report does not reveal who called
    start: datetime
    end: datetime


@dataclass(frozen=True)
class TabletCall:
    call_id: str
    ring_at: datetime
    end_at: datetime | None


@dataclass(frozen=True)
class Match:
    call_id: str
    status: str  # matched | hidden | ambiguous | not_found
    origin: str | None = None
    provider_call_id: str | None = None


@dataclass(frozen=True)
class _Fit:
    provider: ProviderCall
    cover: float
    end_gap: float

    @property
    def rank(self) -> tuple[float, float]:
        return (self.cover, -self.end_gap)


def build_provider_calls(rows: Iterable[ProviderRow], lines: Iterable[str]) -> list[ProviderCall]:
    """The calls that arrived on one of the lines. A line's own number is never returned as a caller."""
    own_lines = frozenset(lines)
    calls: list[ProviderCall] = []
    for row in rows:
        if row.line is not None:
            on_line = row.line in own_lines
        else:
            on_line = row.to_number in own_lines or row.from_number in own_lines
        if not on_line:
            continue
        names_caller = row.from_number is not None and row.from_number not in own_lines
        calls.append(ProviderCall(row.id, row.from_number if names_caller else None, row.start, row.end))
    return sorted(calls, key=lambda call: (call.start, call.id))


def _fit(call: TabletCall, provider: ProviderCall) -> _Fit | None:
    if not provider.start - SLACK <= call.ring_at <= provider.end + SLACK:
        return None
    if call.end_at is None or call.end_at <= call.ring_at:
        return _Fit(provider, 1.0, abs((call.ring_at - provider.start).total_seconds()))
    overlap = (min(call.end_at, provider.end) - max(call.ring_at, provider.start)).total_seconds()
    cover = max(overlap, 0.0) / (call.end_at - call.ring_at).total_seconds()
    if cover < MIN_COVER:
        return None
    return _Fit(provider, cover, abs((call.end_at - provider.end).total_seconds()))


def _tied(chosen: _Fit, other: _Fit) -> bool:
    return (
        abs(chosen.cover - other.cover) <= TIE_COVER
        and abs(chosen.end_gap - other.end_gap) <= TIE_END_SECONDS
    )


def match_calls(
    calls: Iterable[TabletCall],
    provider_calls: Iterable[ProviderCall],
    claimed: Iterable[str] = (),
) -> list[Match]:
    """One provider call serves at most one tablet call. A tie between two callers is never guessed."""
    tablet_calls = list(calls)
    already = frozenset(claimed)
    available = [provider for provider in provider_calls if provider.id not in already]
    options: dict[str, list[_Fit]] = {}
    for call in tablet_calls:
        fits = [fit for fit in (_fit(call, provider) for provider in available) if fit is not None]
        options[call.call_id] = sorted(fits, key=lambda fit: fit.rank, reverse=True)

    pairs = sorted(
        ((fit.rank, call_id, fit) for call_id, fits in options.items() for fit in fits),
        key=lambda pair: (pair[0], pair[1]),
        reverse=True,
    )
    assigned: dict[str, _Fit] = {}
    taken: dict[str, str] = {}
    for _, call_id, fit in pairs:
        if call_id in assigned or fit.provider.id in taken:
            continue
        assigned[call_id] = fit
        taken[fit.provider.id] = call_id

    results: list[Match] = []
    for call in tablet_calls:
        chosen = assigned.get(call.call_id)
        if chosen is None:
            results.append(Match(call.call_id, "not_found"))
            continue
        # A hidden row differs from every named caller, so a tie with one is unclear too.
        rivals = [
            other for other in options[call.call_id]
            if other.provider.id != chosen.provider.id
            and other.provider.id not in taken
            and other.provider.origin != chosen.provider.origin
            and _tied(chosen, other)
        ]
        if rivals:
            results.append(Match(call.call_id, "ambiguous"))
        elif chosen.provider.origin is None:
            results.append(Match(call.call_id, "hidden", None, chosen.provider.id))
        else:
            results.append(Match(call.call_id, "matched", chosen.provider.origin, chosen.provider.id))
    return results
