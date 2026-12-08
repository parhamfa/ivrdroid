from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx
import pytest

from app import caller_lookup_provider as provider
from app.caller_lookup import run_once
from app.crypto import digest_device_token
from app.models import AuditLog, CallerLookup, CallerLookupSettings, Device, Recording

LINE = "+982100000000"
TABLET = "+989100000000"
ANNA = "+989120000001"
DIRECT = "+985100000000"
TOKEN = "made-up-provider-token"
ROW_ID = "00000000-0000-4000-8000-00000000a001"
SECRETS = ("2100000000", "9100000000", "9120000001", TOKEN)
URL = "/api/admin/v1/caller-lookup"
SOON = datetime(2026, 12, 6, 16, 20, tzinfo=timezone.utc)


def device(client) -> dict[str, str]:
    token = "lookup-test-" + "x" * 40
    with client.app.state.database.session() as session:
        session.add(Device(display_name="test", token_hash=digest_device_token(token)))
        session.commit()
    return {"Authorization": f"Bearer {token}"}


def upload_call(client, headers, caller: str, started: str, ended: str | None, seconds: int, result: str = "REMOTE_HANGUP") -> str:
    call = {
        "call_id": str(uuid4()), "started_at": started, "caller": caller, "policy_decision": "IVR_HANDLED",
        "result": result, "duration_seconds": seconds, "events": [],
    }
    if ended:
        call["ended_at"] = ended
    response = client.post("/api/device/v1/events:batch", headers=headers, json={"calls": [call]})
    assert response.status_code == 200, response.text
    return call["call_id"]


def forwarded_call(client, headers) -> str:
    """As the tablet saw it: from the line, ringing one second after the line took the call."""
    return upload_call(client, headers, LINE, "2026-12-06T16:15:37Z", "2026-12-06T16:17:20Z", 103)


def report_row(caller: str, to: str, start: str, end: str, *, row_id: str = ROW_ID, **changes) -> dict:
    """One call as the provider reports it: times in UTC without an offset, numbers with their +."""
    return {
        "id": row_id, "fromNumber": caller, "toNumber": to, "startTime": start, "endTime": end,
        "duration": "00:01:45", "extension": LINE, "recordingId": None, "type": "IVR",
        "reportDispositionType": "Answered", "callSource": "Line", "direction": "Incoming",
        "waitingTime": "00:00:08", "totalCallTime": "00:01:45", "involvedServices": ["IVR"],
        "recordName": "SBC0000000000000000000000000000000@192.0.2.1:5060", **changes,
    }


def report_rows() -> list[dict]:
    return [report_row(ANNA, TABLET, "2026-12-06T16:15:36", "2026-12-06T16:17:21")]


def hidden_rows() -> list[dict]:
    """The same call the way the provider reports about half of them: the line on both sides."""
    return [report_row(LINE, LINE, "2026-12-06T16:15:36", "2026-12-06T16:17:21")]


def provider_answers(monkeypatch, rows: list[dict], *, status: int = 200) -> list[dict]:
    requests: list[dict] = []

    def post(url, token, body):
        requests.append({"url": url, "token": token, **body})
        page = rows if body["pagination"] == provider.FIRST_PAGE else []
        return status, {"data": page, "totalCount": len(rows), "pageNumber": body["pagination"], "pageSize": body["limit"]}

    monkeypatch.setattr(provider, "_post", post)
    return requests


def switch_on(client) -> dict:
    response = client.put(URL, json={"enabled": True, "lines": ["021-0000-0000"], "token": TOKEN})
    assert response.status_code == 200, response.text
    return response.json()


def run(client, now: datetime = SOON) -> None:
    run_once(client.app.state.database, client.app.state.cipher, "https://provider.test", now)


def listed(client, call_id: str) -> dict:
    return next(item for item in client.get("/api/admin/v1/calls").json() if item["id"] == call_id)


def test_a_forwarded_call_gets_its_real_caller(client, monkeypatch) -> None:
    headers = device(client)
    direct = upload_call(client, headers, DIRECT, "2026-12-06T10:00:00Z", "2026-12-06T10:01:00Z", 60)
    forwarded = forwarded_call(client, headers)
    assert listed(client, forwarded)["caller_lookup_status"] is None  # nothing is looked up until it is switched on

    saved = switch_on(client)
    assert saved["lines"] == [LINE] and saved["token_configured"] is True
    assert saved["counts"] == {"pending": 1, "matched": 0, "hidden": 0, "not_found": 0, "ambiguous": 0}
    assert listed(client, forwarded)["caller_lookup_status"] == "pending"

    requests = provider_answers(monkeypatch, report_rows())
    run(client)
    assert requests[0]["token"] == TOKEN and requests[0]["url"] == "https://provider.test" + provider.SEARCH_PATH
    assert (requests[0]["fromDate"], requests[0]["toDate"]) == ("2026-12-05", "2026-12-07")

    row = listed(client, forwarded)
    assert (row["caller"], row["origin_caller"], row["caller_lookup_status"]) == (LINE, ANNA, "matched")
    detail = client.get(f"/api/admin/v1/calls/{forwarded}").json()
    assert (detail["caller"], detail["origin_caller"], detail["caller_lookup_status"]) == (LINE, ANNA, "matched")
    untouched = listed(client, direct)
    assert (untouched["caller"], untouched["origin_caller"], untouched["caller_lookup_status"]) == (DIRECT, None, None)

    status = client.get(URL).json()
    assert status["counts"]["matched"] == 1 and status["last_check_status"] == "ok"
    assert TOKEN not in client.get(URL).text
    # With nothing waiting the provider is left alone.
    before = len(requests)
    run(client)
    assert len(requests) == before


def test_a_call_that_arrives_later_is_found_by_the_worker(client, monkeypatch) -> None:
    headers = device(client)
    switch_on(client)
    ringing = upload_call(client, headers, LINE, "2026-12-06T16:15:37Z", None, 0, result="IN_PROGRESS")
    assert listed(client, ringing)["caller_lookup_status"] is None
    requests = provider_answers(monkeypatch, report_rows())
    run(client)
    assert requests == []  # a call still in progress is not looked up

    client.post("/api/device/v1/events:batch", headers=headers, json={"calls": [{
        "call_id": ringing, "started_at": "2026-12-06T16:15:37Z", "caller": LINE, "policy_decision": "IVR_HANDLED",
        "result": "REMOTE_HANGUP", "duration_seconds": 103, "ended_at": "2026-12-06T16:17:20Z", "events": [],
    }]})
    assert listed(client, ringing)["caller_lookup_status"] == "pending"
    run(client)
    assert listed(client, ringing)["origin_caller"] == ANNA


@pytest.mark.parametrize(("status", "code"), [(401, "token_rejected"), (403, "token_rejected"), (503, "unreachable")])
def test_an_outage_or_a_rejected_token_is_not_a_miss(client, monkeypatch, status: int, code: str) -> None:
    forwarded = forwarded_call(client, device(client))
    switch_on(client)
    provider_answers(monkeypatch, [], status=status)
    run(client, SOON + timedelta(days=30))
    with client.app.state.database.session() as session:
        lookup = session.get(CallerLookup, forwarded)
        assert (lookup.status, lookup.attempts, lookup.next_attempt_at) == ("pending", 0, None)
    assert client.get(URL).json()["last_check_status"] == code

    provider_answers(monkeypatch, report_rows())
    run(client, SOON + timedelta(days=30))
    assert listed(client, forwarded)["origin_caller"] == ANNA


def test_a_report_that_is_cut_off_concludes_nothing(client, monkeypatch) -> None:
    forwarded = forwarded_call(client, device(client))
    switch_on(client)
    requests: list[dict] = []

    def same_page_every_time(url, token, body):
        requests.append(body)
        return 200, {"data": report_rows(), "totalCount": 900, "pageNumber": 1, "pageSize": body["limit"]}

    monkeypatch.setattr(provider, "_post", same_page_every_time)
    run(client, SOON + timedelta(days=30))
    assert listed(client, forwarded)["caller_lookup_status"] == "pending"
    assert client.get(URL).json()["last_check_status"] == "incomplete"
    # The long window was cut off, so the worker also tried the call's own day before giving in.
    assert {(item["fromDate"], item["toDate"]) for item in requests} == {
        ("2026-12-05", "2027-01-06"), ("2026-12-05", "2026-12-08"),
    }


def test_numbers_the_server_cannot_read_are_not_treated_as_a_miss(client, monkeypatch) -> None:
    forwarded = forwarded_call(client, device(client))
    switch_on(client)
    rows = [{**row, "fromNumber": "caller", "toNumber": "line 1", "extension": "line 1"} for row in report_rows()]
    provider_answers(monkeypatch, rows)
    run(client, SOON + timedelta(days=30))
    assert listed(client, forwarded)["caller_lookup_status"] == "pending"
    assert client.get(URL).json()["last_check_status"] == "unexpected"


def test_a_fresh_miss_is_retried_and_an_old_one_gives_up(client, monkeypatch) -> None:
    forwarded = forwarded_call(client, device(client))
    switch_on(client)
    provider_answers(monkeypatch, [])
    run(client, SOON)
    with client.app.state.database.session() as session:
        lookup = session.get(CallerLookup, forwarded)
        assert (lookup.status, lookup.attempts) == ("pending", 1)
        assert lookup.next_attempt_at.replace(tzinfo=timezone.utc) == SOON + timedelta(minutes=1)
    requests = provider_answers(monkeypatch, [])
    run(client, SOON + timedelta(seconds=30))
    assert requests == []  # not due yet
    run(client, SOON + timedelta(days=2))
    assert listed(client, forwarded)["caller_lookup_status"] == "not_found"
    assert listed(client, forwarded)["origin_caller"] is None

    retried = client.post(f"{URL}/retry").json()
    assert retried["counts"] == {"pending": 1, "matched": 0, "hidden": 0, "not_found": 0, "ambiguous": 0}
    provider_answers(monkeypatch, report_rows())
    run(client, SOON + timedelta(days=2))
    assert listed(client, forwarded)["origin_caller"] == ANNA


def test_switching_off_stops_lookups_and_keeps_what_was_found(client, monkeypatch) -> None:
    headers = device(client)
    found = forwarded_call(client, headers)
    switch_on(client)
    provider_answers(monkeypatch, report_rows())
    run(client)
    waiting = upload_call(client, headers, LINE, "2026-12-06T17:00:00Z", "2026-12-06T17:01:00Z", 60)
    assert listed(client, waiting)["caller_lookup_status"] == "pending"

    off = client.put(URL, json={"enabled": False, "lines": [LINE]})
    assert off.status_code == 200 and off.json()["token_configured"] is True
    requests = provider_answers(monkeypatch, report_rows())
    run(client)
    assert requests == []
    assert listed(client, waiting)["caller_lookup_status"] is None
    assert listed(client, found)["origin_caller"] == ANNA


def test_switching_on_needs_a_line_and_a_token(client) -> None:
    assert client.put(URL, json={"enabled": True, "lines": [LINE]}).status_code == 400
    assert client.put(URL, json={"enabled": True, "lines": [], "token": TOKEN}).status_code == 400
    assert client.put(URL, json={"enabled": False, "lines": ["7753"]}).status_code == 422
    assert client.post(f"{URL}/test").status_code == 400


def test_test_connection_reports_a_fixed_reason(client, monkeypatch) -> None:
    switch_on(client)
    provider_answers(monkeypatch, [], status=401)
    rejected = client.post(f"{URL}/test")
    assert rejected.status_code == 400 and rejected.json()["detail"].startswith("Token rejected")
    assert client.get(URL).json()["last_check_status"] == "token_rejected"

    def unreachable(url, token, body):
        raise httpx.ConnectError("no route to 02100000000")

    monkeypatch.setattr(provider, "_post", unreachable)
    failed = client.post(f"{URL}/test")
    assert failed.status_code == 400 and failed.json()["detail"].startswith("Could not reach")
    assert "02100000000" not in failed.text

    provider_answers(monkeypatch, [])
    assert client.post(f"{URL}/test").json()["last_check_status"] == "ok"


def test_marking_a_recording_listened_keeps_the_real_caller(client, monkeypatch) -> None:
    forwarded = forwarded_call(client, device(client))
    switch_on(client)
    provider_answers(monkeypatch, report_rows())
    run(client)
    recording_id = str(uuid4())
    with client.app.state.database.session() as session:
        session.add(Recording(
            id=recording_id, device_id=session.query(Device).one().id, call_id=forwarded, revision_id=1,
            block_id="00000000-0000-4000-8000-000000000102", sequence=1, kind="voicemail",
            captured_at=datetime(2026, 12, 6, 16, 16, tzinfo=timezone.utc), duration_ms=1000,
            stop_reason="caller_hangup", source_size_bytes=10, source_sha256="0" * 64, status="ready",
        ))
        session.commit()
    in_list = client.get("/api/admin/v1/recordings").json()["items"][0]
    assert (in_list["caller"], in_list["origin_caller"], in_list["caller_lookup_status"]) == (LINE, ANNA, "matched")
    marked = client.patch(f"/api/admin/v1/recordings/{recording_id}/listened", json={"listened": True})
    assert marked.status_code == 200, marked.text
    assert (marked.json()["caller"], marked.json()["origin_caller"]) == (LINE, ANNA)
    in_call = client.get(f"/api/admin/v1/calls/{forwarded}").json()["recordings"][0]
    assert in_call["origin_caller"] == ANNA


def test_numbers_and_the_token_stay_out_of_audit_rows_logs_and_plain_storage(client, monkeypatch, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    # A migration test earlier in the same run leaves every existing logger switched off.
    monkeypatch.setattr(logging.getLogger("ivrdroid.caller-lookup"), "disabled", False)
    forwarded_call(client, device(client))
    switch_on(client)
    provider_answers(monkeypatch, report_rows())
    run(client)
    client.post(f"{URL}/test")
    client.post(f"{URL}/retry")

    def broken(url, token, body):
        raise RuntimeError(f"row for {ANNA} with {TOKEN}")

    monkeypatch.setattr(provider, "_post", broken)
    upload_call(client, device_again(client), LINE, "2026-12-06T17:00:00Z", "2026-12-06T17:01:00Z", 60)
    from app.caller_lookup import run_caller_lookup

    run_caller_lookup(client.app)  # the scheduled entry point swallows and logs the failure

    with client.app.state.database.session() as session:
        audit_text = json.dumps([
            [row.action, row.target, row.details]
            for row in session.query(AuditLog).filter(AuditLog.action.like("caller_lookup.%"))
        ])
        settings = session.get(CallerLookupSettings, 1)
        stored = json.dumps([settings.lines_encrypted, settings.token_encrypted, *[
            [row.origin_encrypted, row.provider_call_id] for row in session.query(CallerLookup)
        ]])
    assert "caller_lookup.settings_updated" in audit_text
    assert "Caller lookup run failed: RuntimeError" in caplog.text
    for secret in SECRETS:
        assert secret not in audit_text
        assert secret not in caplog.text
        assert secret not in stored


def device_again(client) -> dict[str, str]:
    token = "lookup-test-" + "y" * 40
    with client.app.state.database.session() as session:
        session.add(Device(display_name="second", token_hash=digest_device_token(token)))
        session.commit()
    return {"Authorization": f"Bearer {token}"}


def test_a_hidden_caller_is_said_to_be_hidden_at_once(client, monkeypatch) -> None:
    headers = device(client)
    forwarded = forwarded_call(client, headers)
    switch_on(client)
    provider_answers(monkeypatch, hidden_rows())
    run(client)
    row = listed(client, forwarded)
    assert (row["caller"], row["origin_caller"], row["caller_lookup_status"]) == (LINE, None, "hidden")
    assert client.get(URL).json()["counts"]["hidden"] == 1
    assert client.get(URL).json()["last_check_status"] == "ok"
    with client.app.state.database.session() as session:
        lookup = session.get(CallerLookup, forwarded)
        assert (lookup.provider_call_id, lookup.origin_encrypted, lookup.next_attempt_at) == (ROW_ID, None, None)

    # The hidden row is spoken for: a second call in the same seconds is not put on it.
    second = upload_call(client, headers, LINE, "2026-12-06T16:15:40Z", "2026-12-06T16:17:19Z", 99)
    run(client)
    assert listed(client, second)["caller_lookup_status"] == "pending"

    # Retry looks again, and finds the caller once the provider has corrected the same row.
    assert client.post(f"{URL}/retry").json()["counts"]["pending"] == 2
    provider_answers(monkeypatch, report_rows())
    run(client)
    assert (listed(client, forwarded)["origin_caller"], listed(client, forwarded)["caller_lookup_status"]) == (ANNA, "matched")


def test_a_call_between_a_hidden_and_a_named_row_is_unclear(client, monkeypatch) -> None:
    forwarded = forwarded_call(client, device(client))
    switch_on(client)
    other = report_row(ANNA, TABLET, "2026-12-06T16:15:35", "2026-12-06T16:17:22", row_id="00000000-0000-4000-8000-00000000a002")
    provider_answers(monkeypatch, [*hidden_rows(), other])
    run(client)
    row = listed(client, forwarded)
    assert (row["origin_caller"], row["caller_lookup_status"]) == (None, "ambiguous")


def test_the_token_is_sent_the_way_the_portal_hands_it_out() -> None:
    assert provider.credential("abc.def") == "Custom abc.def"
    assert provider.credential(" Custom  abc.def\n") == "Custom abc.def"
    for unusable in ("", "one two three", "Custom abc\u06f1", "4 abc"):
        with pytest.raises(provider.ProviderAuthError):
            provider.credential(unusable)


def test_the_report_is_read_page_by_page(monkeypatch) -> None:
    rows = [
        report_row(ANNA, TABLET, f"2026-12-06 10:{index:02d}:00", f"2026-12-06 10:{index:02d}:05", row_id=f"row-{index}")
        for index in range(5)
    ]
    # As seen on the real report: the total counts a row that is never returned, so one page comes back short.
    pages = {1: rows[0:1], 2: rows[1:3], 3: rows[3:5]}
    asked: list[int] = []

    def post(url, token, body):
        asked.append(body["pagination"])
        return 200, {"data": pages.get(body["pagination"], []), "totalCount": 6, "pageNumber": body["pagination"], "pageSize": 2}

    monkeypatch.setattr(provider, "_post", post)
    report = provider.fetch_report("https://provider.test", TOKEN, SOON.date(), SOON.date())
    assert (len(report.rows), report.complete, asked) == (5, True, [1, 2, 3])
    first = min(report.rows, key=lambda row: row.start)
    assert (first.id, first.line, first.from_number, first.to_number) == ("row-0", LINE, ANNA, TABLET)
    assert first.start == datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc)  # no offset means UTC
    assert first.end - first.start == timedelta(seconds=5)
    assert provider.fetch_report("https://provider.test", TOKEN, SOON.date(), SOON.date(), page_cap=2).complete is False


def test_a_row_without_an_end_gets_one_from_its_length(monkeypatch) -> None:
    row = report_row(ANNA, TABLET, "2026-12-06T10:00:00", None, totalCallTime="00:01:10", id=7)
    monkeypatch.setattr(provider, "_post", lambda url, token, body: (200, {"data": [row] if body["pagination"] == 1 else []}))
    report = provider.fetch_report("https://provider.test", TOKEN, SOON.date(), SOON.date())
    assert report.complete is True and report.rows[0].end - report.rows[0].start == timedelta(seconds=70)
    assert len(report.rows[0].id) == 40  # no usable id from the provider: one is derived


@pytest.mark.parametrize("document", [None, [], {"data": "none"}, {"data": [7]}, {"data": [{"id": 1, "startTime": 5}]}])
def test_an_unknown_answer_is_an_error_not_an_empty_report(monkeypatch, document) -> None:
    monkeypatch.setattr(provider, "_post", lambda url, token, body: (200, document))
    with pytest.raises(provider.ProviderUnexpected):
        provider.fetch_report("https://provider.test", TOKEN, SOON.date(), SOON.date())
