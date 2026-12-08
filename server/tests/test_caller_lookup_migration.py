import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from app.config import load_settings
from app.database import Base

NEW_TABLES = {"caller_lookup_settings", "caller_lookups"}


def test_caller_lookup_migration_is_additive_and_reversible(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'migration.db'}"
    monkeypatch.setenv("IVRDROID_DATABASE_URL", url)
    load_settings.cache_clear()
    engine = create_engine(url)
    Base.metadata.create_all(
        engine,
        tables=[table for table in Base.metadata.sorted_tables if table.name not in NEW_TABLES],
    )
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO devices (id, display_name, token_hash, app_version, helper_version, status, enrolled_at) VALUES ('d', 'test', 'hash', '0', '0', '{}', CURRENT_TIMESTAMP)"))
        connection.execute(text("INSERT INTO call_records (id, device_id, started_at, caller_last4, policy_decision, menu_path, result, duration_seconds, terminal_notification_scheduled, events, received_at) VALUES ('call', 'd', CURRENT_TIMESTAMP, '', 'IVR_HANDLED', '[]', 'REMOTE_HANGUP', 0, 0, '[]', CURRENT_TIMESTAMP)"))
    before = inspect(engine).get_columns("call_records")
    config = Config("alembic.ini")
    try:
        command.stamp(config, "0011_email_settings")
        command.upgrade(config, "0012_caller_lookup")
        inspector = inspect(engine)
        assert NEW_TABLES <= set(inspector.get_table_names())
        assert [column["name"] for column in inspector.get_columns("call_records")] == [column["name"] for column in before]
        with engine.begin() as connection:
            connection.execute(text("INSERT INTO caller_lookup_settings (id, updated_by) VALUES (1, 'system')"))
            assert connection.execute(text("SELECT enabled, lines_encrypted, token_encrypted FROM caller_lookup_settings")).one() == (False, None, None)
            connection.execute(text("INSERT INTO caller_lookups (call_id) VALUES ('call')"))
            assert connection.execute(text("SELECT status, attempts, origin_encrypted FROM caller_lookups")).one() == ("pending", 0, None)
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(text("UPDATE caller_lookups SET status = 'guessed' WHERE call_id = 'call'"))
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(text("INSERT INTO caller_lookup_settings (id, updated_by) VALUES (2, 'system')"))
        command.downgrade(config, "0011_email_settings")
        assert not NEW_TABLES & set(inspect(engine).get_table_names())
        with engine.connect() as connection:
            assert connection.execute(text("SELECT id FROM call_records")).scalar_one() == "call"
    finally:
        engine.dispose()
        load_settings.cache_clear()
