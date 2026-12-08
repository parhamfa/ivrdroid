"""Find who really called when a call reached the tablet through a virtual line.

The tablet only sees the line's number. A worker asks the line's provider for its call report and
keeps the caller it names beside the call. Call records and their ingestion are never touched.
"""
from __future__ import annotations

import json
import logging
import threading
import traceback
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI
from sqlalchemy import func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from . import caller_lookup_provider as provider
from .caller_lookup_match import TabletCall, build_provider_calls, match_calls
from .crypto import DataCipher
from .models import CallRecord, CallerLookup, CallerLookupSettings, utcnow

LOGGER = logging.getLogger("ivrdroid.caller-lookup")
_local_lock = threading.Lock()
_LOCK_ID = 0x4956524C4B50
# After a miss on a fresh call the provider's report may simply be late.
RETRY_MINUTES = (1, 2, 5, 15, 60)
GIVE_UP_AFTER = timedelta(hours=24)
# A call the tablet never closed is looked up by its ring alone once it is clearly over.
STALE_IN_PROGRESS = timedelta(hours=6)
# Days of calls resolved per run; the short window is the fallback when the long report is cut off.
WINDOW_DAYS = (31, 1)
DISCOVER_LIMIT = 2000


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def initialize_caller_lookup_settings(session: Session, actor: str, *, lock: bool = False) -> CallerLookupSettings:
    statement = select(CallerLookupSettings).where(CallerLookupSettings.id == 1)
    if lock:
        statement = statement.with_for_update()
    row = session.scalar(statement)
    if row is None:
        row = CallerLookupSettings(id=1, enabled=False, updated_by=actor)
        session.add(row)
        session.flush()
    return row


def read_lines(cipher: DataCipher, row: CallerLookupSettings) -> list[str]:
    if not row.lines_encrypted:
        return []
    return [str(line) for line in json.loads(cipher.decrypt(row.lines_encrypted))]


def store_lines(cipher: DataCipher, row: CallerLookupSettings, lines: list[str]) -> None:
    row.lines_encrypted = cipher.encrypt(json.dumps(lines)) if lines else None


def lookup_ready(row: CallerLookupSettings | None) -> bool:
    return bool(row is not None and row.enabled and row.token_encrypted and row.lines_encrypted)


@dataclass(frozen=True)
class LookupContext:
    """What the serializers need for a set of calls, loaded once."""

    cipher: DataCipher
    active: bool
    lines: frozenset[str]
    rows: dict[str, CallerLookup]

    def fields(self, call: CallRecord, caller: str | None) -> dict[str, str | None]:
        row = self.rows.get(call.id)
        if row is not None and row.status == "matched" and row.origin_encrypted:
            return {"origin_caller": self.cipher.decrypt(row.origin_encrypted), "caller_lookup_status": "matched"}
        if row is not None and row.status in {"not_found", "ambiguous", "hidden"}:
            return {"origin_caller": None, "caller_lookup_status": row.status}
        # While lookup is off nothing is being looked up, so nothing may claim to be.
        waiting = row is not None or (caller in self.lines and call.result != "IN_PROGRESS")
        return {"origin_caller": None, "caller_lookup_status": "pending" if self.active and waiting else None}


def load_lookup_context(session: Session | None, cipher: DataCipher, call_ids: list[str]) -> LookupContext:
    if session is None:
        return LookupContext(cipher, False, frozenset(), {})
    rows = {
        row.call_id: row
        for row in session.scalars(select(CallerLookup).where(CallerLookup.call_id.in_(call_ids)))
    } if call_ids else {}
    settings = session.get(CallerLookupSettings, 1)
    active = lookup_ready(settings)
    return LookupContext(cipher, active, frozenset(read_lines(cipher, settings)) if active else frozenset(), rows)


def lookup_counts(session: Session) -> dict[str, int]:
    counts = {"pending": 0, "matched": 0, "hidden": 0, "not_found": 0, "ambiguous": 0}
    for status, total in session.execute(select(CallerLookup.status, func.count()).group_by(CallerLookup.status)):
        counts[status] = int(total)
    return counts


def reset_unresolved(session: Session) -> int:
    """Hidden calls go back too: the provider may have corrected its report since."""
    result = session.execute(
        update(CallerLookup)
        .where(CallerLookup.status.in_(["not_found", "ambiguous", "hidden"]))
        .values(status="pending", attempts=0, next_attempt_at=None, provider_call_id=None, updated_at=utcnow()),
    )
    return int(result.rowcount or 0)


def discover(session: Session, cipher: DataCipher, lines: list[str], now: datetime | None = None) -> int:
    """Queue every finished call whose caller is one of the lines. Local database only; safe to repeat."""
    if not lines:
        return 0
    now = now or utcnow()
    candidates = session.scalars(
        select(CallRecord)
        .outerjoin(CallerLookup, CallerLookup.call_id == CallRecord.id)
        .where(
            CallerLookup.call_id.is_(None),
            CallRecord.caller_encrypted.is_not(None),
            CallRecord.caller_last4.in_({line[-4:] for line in lines}),
            or_(CallRecord.result != "IN_PROGRESS", CallRecord.started_at < now - STALE_IN_PROGRESS),
        )
        .order_by(CallRecord.started_at)
        .limit(DISCOVER_LIMIT),
    ).all()
    found = [call.id for call in candidates if cipher.decrypt(call.caller_encrypted) in lines]
    if found:
        insert = sqlite_insert if session.get_bind().dialect.name == "sqlite" else postgres_insert
        session.execute(
            insert(CallerLookup)
            .values([
                {"call_id": call_id, "status": "pending", "attempts": 0, "created_at": now, "updated_at": now}
                for call_id in found
            ])
            .on_conflict_do_nothing(index_elements=["call_id"]),
        )
    return len(found)


@contextmanager
def _worker_lock(database):
    """Its own lock: the recording worker holds its lock through audio processing."""
    if not _local_lock.acquire(blocking=False):
        yield False
        return
    connection = None
    locked = False
    try:
        if database.engine.dialect.name == "postgresql":
            connection = database.engine.connect()
            locked = bool(connection.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": _LOCK_ID}))
        else:
            locked = True
        yield locked
    finally:
        try:
            if connection is not None:
                if locked:
                    connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": _LOCK_ID})
                connection.close()
        finally:
            _local_lock.release()


def run_caller_lookup(app: FastAPI) -> None:
    with _worker_lock(app.state.database) as locked:
        if not locked:
            return
        try:
            run_once(app.state.database, app.state.cipher, app.state.settings.caller_lookup_base_url)
        except Exception as error:
            # No traceback text: an exception message may quote a row, and rows hold phone numbers.
            frame = traceback.extract_tb(error.__traceback__)[-1]
            LOGGER.error("Caller lookup run failed: %s at %s:%s", type(error).__name__, frame.name, frame.lineno)


def _record_check(database, status: str, now: datetime) -> None:
    with database.session() as session:
        row = session.get(CallerLookupSettings, 1)
        if row is not None:
            row.last_check_at = now
            row.last_check_status = status
            session.commit()


def _call_end(call: CallRecord) -> datetime | None:
    if call.ended_at is not None:
        return _utc(call.ended_at)
    if call.duration_seconds and call.duration_seconds > 0:
        return _utc(call.started_at) + timedelta(seconds=call.duration_seconds)
    return None


def run_once(database, cipher: DataCipher, base_url: str, now: datetime | None = None) -> None:
    now = now or utcnow()
    with database.session() as session:
        settings = session.get(CallerLookupSettings, 1)
        if not lookup_ready(settings):
            return
        lines = read_lines(cipher, settings)
        token = cipher.decrypt(settings.token_encrypted)
        discover(session, cipher, lines, now)
        session.commit()
        oldest = session.scalar(
            select(func.min(CallRecord.started_at))
            .join(CallerLookup, CallerLookup.call_id == CallRecord.id)
            .where(
                CallerLookup.status == "pending",
                or_(CallerLookup.next_attempt_at.is_(None), CallerLookup.next_attempt_at <= now),
            ),
        )
    if oldest is None:
        return  # the provider is only contacted after a call came through a line
    oldest = _utc(oldest)

    # No database session is open while the provider is on the wire.
    report = None
    window_end = oldest
    for days in WINDOW_DAYS:
        window_end = oldest + timedelta(days=days)
        first_day = oldest.astimezone(provider.PROVIDER_CLOCK).date() - timedelta(days=1)
        last_day = min(window_end, now).astimezone(provider.PROVIDER_CLOCK).date() + timedelta(days=1)
        try:
            report = provider.fetch_report(base_url, token, first_day, last_day)
        except provider.ProviderError as error:
            # An outage or a rejected token is not a miss: rows stay pending and catch up later.
            _record_check(database, error.code, now)
            return
        if report.complete:
            break
    if report is None or not report.complete:
        _record_check(database, "incomplete", now)
        return
    provider_calls = build_provider_calls(report.rows, lines)
    if report.rows and not provider_calls:
        # Rows came back but none is on the line: the numbers are spelled in a way this server cannot read.
        _record_check(database, "unexpected", now)
        return

    with database.session() as session:
        pending = session.execute(
            select(CallerLookup, CallRecord)
            .join(CallRecord, CallRecord.id == CallerLookup.call_id)
            .where(
                CallerLookup.status == "pending",
                CallRecord.started_at >= oldest,
                CallRecord.started_at < window_end,
            )
            .order_by(CallRecord.started_at),
        ).all()
        claimed = set(session.scalars(
            select(CallerLookup.provider_call_id)
            .join(CallRecord, CallRecord.id == CallerLookup.call_id)
            .where(
                # A hidden row is spoken for as well, or a later call could be handed its neighbour.
                CallerLookup.status.in_(["matched", "hidden"]),
                CallerLookup.provider_call_id.is_not(None),
                CallRecord.started_at >= oldest - timedelta(days=1),
                CallRecord.started_at < window_end + timedelta(days=1),
            ),
        ))
        tablet_calls = [TabletCall(call.id, _utc(call.started_at), _call_end(call)) for _, call in pending]
        results = {
            item.call_id: item
            for item in match_calls(tablet_calls, provider_calls, claimed)
        }
        for lookup, call in pending:
            result = results[call.id]
            lookup.updated_at = now
            lookup.next_attempt_at = None
            if result.status == "matched" and result.origin:
                lookup.status = "matched"
                lookup.origin_encrypted = cipher.encrypt(result.origin)
                lookup.provider_call_id = result.provider_call_id
                lookup.matched_at = now
            elif result.status == "hidden":
                # Final at once: the provider's oldest rows are still hidden, so waiting gains nothing.
                lookup.status = "hidden"
                lookup.provider_call_id = result.provider_call_id
            elif result.status == "ambiguous":
                lookup.status = "ambiguous"
            elif now - _utc(call.started_at) >= GIVE_UP_AFTER:
                lookup.status = "not_found"
            else:
                lookup.attempts += 1
                minutes = RETRY_MINUTES[min(lookup.attempts, len(RETRY_MINUTES)) - 1]
                lookup.next_attempt_at = now + timedelta(minutes=minutes)
        settings = session.get(CallerLookupSettings, 1)
        if settings is not None:
            settings.last_check_at = now
            settings.last_check_status = "ok"
        session.commit()
