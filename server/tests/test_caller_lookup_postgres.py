"""Run against an explicitly supplied disposable PostgreSQL database."""
import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from app.caller_lookup import _LOCK_ID, run_caller_lookup
from app.main import create_app
from app.models import CallerLookup
from test_caller_lookup import (
    ANNA, DIRECT, URL, device, forwarded_call, hidden_rows, listed, provider_answers, report_rows, switch_on, upload_call,
)


@pytest.mark.skipif(not os.environ.get("IVRDROID_TEST_POSTGRES_URL"), reason="Disposable PostgreSQL URL required")
def test_lookup_runs_on_postgres_through_the_scheduled_entry_point(settings, monkeypatch):
    url = make_url(os.environ["IVRDROID_TEST_POSTGRES_URL"])
    schema = "caller_lookup_" + uuid4().hex
    engine = create_engine(url)
    with engine.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    isolated = url.update_query_dict({"options": f"-csearch_path={schema}"})
    application = create_app(settings.model_copy(update={"database_url": isolated.render_as_string(hide_password=False)}))
    try:
        with TestClient(application) as client:
            headers = device(client)
            direct = upload_call(client, headers, DIRECT, "2026-12-06T10:00:00Z", "2026-12-06T10:01:00Z", 60)
            forwarded = forwarded_call(client, headers)
            # Saving queues the call; saving again must not trip over the row that is already there.
            assert switch_on(client)["counts"]["pending"] == 1
            assert switch_on(client)["counts"]["pending"] == 1

            requests = provider_answers(monkeypatch, hidden_rows())
            # While another server process holds the lock, the scheduled run steps aside and asks nothing.
            with engine.connect() as other:
                assert other.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": _LOCK_ID}) is True
                run_caller_lookup(application)
                assert requests == []
                other.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": _LOCK_ID})
            run_caller_lookup(application)
            assert len(requests) == 1
            assert listed(client, forwarded)["caller_lookup_status"] == "hidden"
            assert listed(client, direct)["caller_lookup_status"] is None

            assert client.post(f"{URL}/retry").json()["counts"] == {
                "pending": 1, "matched": 0, "hidden": 0, "not_found": 0, "ambiguous": 0,
            }
            provider_answers(monkeypatch, report_rows())
            run_caller_lookup(application)
            row = listed(client, forwarded)
            assert (row["origin_caller"], row["caller_lookup_status"]) == (ANNA, "matched")
            assert client.get(URL).json()["last_check_status"] == "ok"

            with pytest.raises(IntegrityError), application.state.database.session() as session:
                session.add(CallerLookup(call_id=direct, status="guessed"))
                session.commit()
    finally:
        application.state.database.engine.dispose()
        with engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        engine.dispose()
