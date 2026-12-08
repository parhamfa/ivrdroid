"""Read the call report of a virtual-line provider (Daftareshoma). The only module that knows its shape.

Nothing here may put provider text, a number or the token into an error or a log line: every
failure becomes one of three fixed codes.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any

import httpx

from .caller_lookup_match import ProviderRow
from .phone import normalize_phone

SEARCH_PATH = "/api/Customize/CustomerCallSearch"
# Seen on real rows on 2026-12-08 (docs/VERIFICATION.md): pages count from 1, newest call first;
# a time without an offset is UTC; the portal hands the token out as "Custom <token>".
PAGE_SIZE = 100
FIRST_PAGE = 1
PAGE_CAP = 40
PROVIDER_CLOCK = timezone.utc
AUTH_SCHEME = "Custom"
TIMEOUT_SECONDS = 15.0


class ProviderError(Exception):
    code = "unexpected"

    def __init__(self) -> None:
        super().__init__(self.code)


class ProviderAuthError(ProviderError):
    code = "token_rejected"


class ProviderUnavailable(ProviderError):
    code = "unreachable"


class ProviderUnexpected(ProviderError):
    code = "unexpected"


@dataclass(frozen=True)
class Report:
    rows: list[ProviderRow]
    # False when the provider holds more rows than were read. Then nothing may be concluded as missing.
    complete: bool


def credential(token: str) -> str:
    """The Authorization value. Accepts the token alone or the way the portal copies it, scheme included."""
    parts = token.split()
    if len(parts) == 1:
        parts = [AUTH_SCHEME, parts[0]]
    if len(parts) != 2 or not parts[0].isalpha() or not parts[1].isascii():
        raise ProviderAuthError()
    return f"{parts[0]} {parts[1]}"


def _post(url: str, token: str, body: dict[str, Any]) -> tuple[int, Any]:
    """One request. Tests replace this function; nothing else in the server reaches the provider."""
    response = httpx.post(
        url,
        json=body,
        headers={"Authorization": credential(token), "Accept": "application/json"},
        timeout=TIMEOUT_SECONDS,
    )
    try:
        return response.status_code, response.json()
    except ValueError:
        return response.status_code, None


def _page(base_url: str, token: str, body: dict[str, Any]) -> dict[str, Any]:
    try:
        status, document = _post(f"{base_url.rstrip('/')}{SEARCH_PATH}", token, body)
    except httpx.HTTPError:
        raise ProviderUnavailable() from None
    if status in {401, 403}:
        raise ProviderAuthError()
    if status >= 500 or status == 429:
        raise ProviderUnavailable()
    if status != 200 or not isinstance(document, dict) or not isinstance(document.get("data"), list):
        raise ProviderUnexpected()
    return document


def fetch_report(base_url: str, token: str, first_day: date, last_day: date, *, page_cap: int = PAGE_CAP) -> Report:
    """Every call the account reports between two days, both included."""
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    asked = 0
    complete = False
    for page in range(FIRST_PAGE, FIRST_PAGE + page_cap):
        document = _page(base_url, token, {
            "fromDate": first_day.isoformat(),
            "toDate": last_day.isoformat(),
            "limit": PAGE_SIZE,
            "pagination": page,
        })
        data = document["data"]
        if not data:
            complete = True
            break
        fresh = 0
        for row in data:
            if not isinstance(row, dict):
                raise ProviderUnexpected()
            key = _row_id(row)
            if key not in seen:
                seen.add(key)
                rows.append(row)
                fresh += 1
        if fresh == 0:
            break  # the same page again: paging is not doing what this reader expects
        # The provider's total can count a row it never returns, and a page can come back one short,
        # so neither "rows == total" nor "a short page" marks the end. Pages asked for do.
        size = document.get("pageSize")
        asked += size if isinstance(size, int) and not isinstance(size, bool) and size > 0 else PAGE_SIZE
        total = document.get("totalCount")
        if isinstance(total, int) and not isinstance(total, bool) and asked >= total:
            complete = True
            break
    parsed = [parsed_row for parsed_row in (_row(row) for row in rows) if parsed_row is not None]
    if rows and not parsed:
        raise ProviderUnexpected()
    return Report(rows=parsed, complete=complete)


def check_connection(base_url: str, token: str, today: date) -> None:
    """Raises a ProviderError unless the provider accepts the token and answers in the known shape."""
    _page(base_url, token, {
        "fromDate": today.isoformat(),
        "toDate": today.isoformat(),
        "limit": 1,
        "pagination": FIRST_PAGE,
    })


def _row_id(row: dict[str, Any]) -> str:
    """The provider's own call id, which stays the same if it later corrects the row."""
    call_id = row.get("id")
    if isinstance(call_id, str) and 0 < len(call_id) <= 64 and call_id.isascii():
        return call_id
    parts = [str(row.get(name, "")) for name in ("id", "startTime", "fromNumber", "toNumber", "type")]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:40]


def _row(row: dict[str, Any]) -> ProviderRow | None:
    start = _time(row.get("startTime"))
    if start is None:
        return None
    end = _time(row.get("endTime"))
    if end is None or end < start:
        end = start + timedelta(seconds=_seconds(row.get("totalCallTime")) or _seconds(row.get("duration")))
    return ProviderRow(
        id=_row_id(row),
        line=provider_number(row.get("extension")),
        from_number=provider_number(row.get("fromNumber")),
        to_number=provider_number(row.get("toNumber")),
        start=start,
        end=end,
    )


def provider_number(raw: Any) -> str | None:
    """E.164 for the spellings a provider may use, including a national number without its leading 0."""
    if not isinstance(raw, str):
        raw = str(raw) if isinstance(raw, int) and not isinstance(raw, bool) else ""
    number = normalize_phone(raw)
    if number is None:
        digits = raw.strip()
        if digits.isascii() and digits.isdigit() and len(digits) == 10 and not digits.startswith("0"):
            return f"+98{digits}"
    return number


def _time(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip().replace(" ", "T", 1)
    if text.endswith("Z"):
        text = f"{text[:-1]}+00:00"
    try:
        value = datetime.fromisoformat(text)
    except ValueError:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=PROVIDER_CLOCK)
    return value.astimezone(timezone.utc)


def _seconds(raw: Any) -> int:
    if isinstance(raw, bool):
        return 0
    if isinstance(raw, (int, float)):
        return max(int(raw), 0)
    if isinstance(raw, str):
        parts = raw.strip().split(":")
        try:
            numbers = [int(float(part)) for part in parts]
        except ValueError:
            return 0
        if 1 <= len(numbers) <= 3 and all(number >= 0 for number in numbers):
            total = 0
            for number in numbers:
                total = total * 60 + number
            return total
    return 0
