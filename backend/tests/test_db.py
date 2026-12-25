"""SQLite additive-migration regressions."""

from pathlib import Path

from sqlmodel import SQLModel, create_engine

from app import models  # noqa: F401 — register tables in metadata
from app.db import _migrate_sqlite


def test_sqlite_migration_adds_message_transport_context(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    legacy_engine = create_engine(f"sqlite:///{db_path}")
    SQLModel.metadata.create_all(legacy_engine)
    with legacy_engine.connect() as conn:
        conn.exec_driver_sql(
            """
            INSERT INTO message
                (thread_id, external_id, direction, sender, is_bulk, sent_at)
            VALUES
                (1, 'm1', 'INBOUND', 'sender@example.com', 1,
                 '2026-01-01 00:00:00')
            """
        )
        conn.exec_driver_sql("ALTER TABLE message DROP COLUMN is_bulk")
        conn.commit()

    _migrate_sqlite(legacy_engine)

    with legacy_engine.connect() as conn:
        columns = {
            row[1]: row
            for row in conn.exec_driver_sql("PRAGMA table_info(message)")
        }
        stored_is_bulk = conn.exec_driver_sql(
            "SELECT is_bulk FROM message WHERE external_id = 'm1'"
        ).scalar()

    assert "is_bulk" in columns
    assert stored_is_bulk == 0
