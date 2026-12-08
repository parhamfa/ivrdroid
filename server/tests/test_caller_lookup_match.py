from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.caller_lookup_match import ProviderRow, TabletCall, build_provider_calls, match_calls

LINE = "+982100000000"
OTHER_LINE = "+982100000009"
TABLET = "+989100000000"
OWNER = "+989100000007"
ANNA = "+989120000001"
BORNA = "+989120000002"


def at(clock: str, day: int = 6) -> datetime:
    hour, minute, second = (int(part) for part in clock.split(":"))
    return datetime(2026, 12, day, hour, minute, second, tzinfo=timezone.utc)


def row(
    row_id: str,
    caller: str | None,
    start: str,
    end: str,
    *,
    to: str = TABLET,
    line: str | None = LINE,
    day: int = 6,
    end_day: int | None = None,
) -> ProviderRow:
    return ProviderRow(row_id, line, caller, to, at(start, day), at(end, end_day or day))


def hidden(row_id: str, start: str, end: str) -> ProviderRow:
    """The report repeats the line's number on both sides: it does not say who called."""
    return row(row_id, LINE, start, end, to=LINE)


def tablet(call_id: str, ring: str, end: str | None, *, day: int = 6, end_day: int | None = None) -> TabletCall:
    return TabletCall(call_id, at(ring, day), at(end, end_day or day) if end else None)


def evening_burst() -> list[ProviderRow]:
    """Five calls in four minutes, with the timings and the hidden rows a real line reported."""
    return [
        hidden("r1", "16:15:36", "16:17:21"),
        hidden("r2", "16:17:28", "16:18:06"),
        row("r3", BORNA, "16:18:11", "16:18:13"),
        hidden("r4", "16:18:36", "16:18:53"),
        row("r5", ANNA, "16:18:57", "16:19:07"),
    ]


def resolve(calls: list[TabletCall], rows: list[ProviderRow], claimed: tuple[str, ...] = ()) -> dict[str, tuple]:
    results = match_calls(calls, build_provider_calls(rows, [LINE]), claimed)
    return {item.call_id: (item.status, item.origin, item.provider_call_id) for item in results}


def test_burst_gives_each_tablet_call_its_own_row() -> None:
    calls = [
        tablet("first", "16:15:37", "16:17:20"),
        tablet("second", "16:17:32", "16:18:07"),
        tablet("third", "16:18:59", "16:19:07"),
    ]
    assert resolve(calls, evening_burst()) == {
        "first": ("hidden", None, "r1"),
        "second": ("hidden", None, "r2"),
        "third": ("matched", ANNA, "r5"),
    }


def test_a_call_on_a_hidden_row_is_not_handed_a_neighbours_caller() -> None:
    # Borna's own call starts four seconds after this tablet call ends.
    assert resolve([tablet("second", "16:17:32", "16:18:07")], evening_burst()) == {"second": ("hidden", None, "r2")}


def test_a_row_matched_earlier_is_not_reused() -> None:
    again = [tablet("late", "16:18:58", "16:19:06")]
    assert resolve(again, evening_burst(), claimed=("r5",)) == {"late": ("not_found", None, None)}
    assert resolve([tablet("late", "16:15:38", "16:17:19")], evening_burst(), claimed=("r1",)) == {
        "late": ("not_found", None, None),
    }


def test_a_line_is_never_returned_as_the_caller() -> None:
    rows = [row("out", LINE, "09:00:00", "09:00:31")]
    assert resolve([tablet("a", "09:00:04", "09:00:31")], rows) == {"a": ("hidden", None, "out")}


def test_a_caller_the_line_once_forwarded_to_is_still_a_caller() -> None:
    rows = [
        row("old", ANNA, "08:00:00", "08:01:00", to=OWNER, day=1),
        row("now", OWNER, "09:00:00", "09:00:40"),
    ]
    assert resolve([tablet("test", "09:00:05", "09:00:40")], rows) == {"test": ("matched", OWNER, "now")}


def test_rows_of_another_line_on_the_account_are_ignored() -> None:
    rows = [row("x", ANNA, "09:00:00", "09:00:40", line=OTHER_LINE)]
    assert resolve([tablet("a", "09:00:05", "09:00:40")], rows) == {"a": ("not_found", None, None)}
    assert build_provider_calls(rows, [LINE, OTHER_LINE])[0].origin == ANNA


def test_a_row_without_its_line_is_placed_by_its_numbers() -> None:
    rows = [
        row("kept", ANNA, "09:00:00", "09:00:40", to=LINE, line=None),
        row("dropped", BORNA, "10:00:00", "10:00:40", line=None),
    ]
    assert [(call.id, call.origin) for call in build_provider_calls(rows, [LINE])] == [("kept", ANNA)]


def test_two_callers_in_the_same_seconds_are_not_guessed() -> None:
    rows = [row("a", ANNA, "12:00:00", "12:01:06"), row("b", BORNA, "12:00:01", "12:01:07")]
    assert resolve([tablet("only", "12:00:04", "12:01:06")], rows) == {"only": ("ambiguous", None, None)}
    # With both tablet calls present each row is taken once, so nothing is unclear.
    both = [tablet("x", "12:00:03", "12:01:06"), tablet("y", "12:00:04", "12:01:07")]
    assert {status for status, _, _ in resolve(both, rows).values()} == {"matched"}


def test_a_hidden_row_beside_a_named_one_is_not_guessed_either() -> None:
    rows = [row("named", ANNA, "12:00:00", "12:01:06"), hidden("blank", "12:00:01", "12:01:07")]
    assert resolve([tablet("only", "12:00:04", "12:01:06")], rows) == {"only": ("ambiguous", None, None)}
    rows = [hidden("one", "12:00:00", "12:01:06"), hidden("two", "12:00:01", "12:01:07")]
    assert resolve([tablet("only", "12:00:04", "12:01:06")], rows)["only"][0] == "hidden"


def test_a_call_without_an_end_time_matches_on_its_ring() -> None:
    assert resolve([tablet("stock", "16:18:59", None)], evening_burst()) == {"stock": ("matched", ANNA, "r5")}


def test_a_call_across_midnight_matches() -> None:
    rows = [row("n", ANNA, "23:59:40", "00:01:18", day=6, end_day=7)]
    calls = [tablet("night", "23:59:43", "00:01:17", day=6, end_day=7)]
    assert resolve(calls, rows) == {"night": ("matched", ANNA, "n")}


def test_a_call_far_from_any_row_is_not_found() -> None:
    assert resolve([tablet("lost", "15:00:00", "15:01:00")], evening_burst()) == {"lost": ("not_found", None, None)}
