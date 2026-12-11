from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from backend.migrate import MIGRATIONS, MigrationError, apply_migrations, main
from backend.services import db, store, users


def test_clean_migrations_and_repeat(admin_db, capsys):
    assert apply_migrations() == [file.name for file in sorted(MIGRATIONS.glob("*.sql"))]
    assert apply_migrations() == []
    main()
    assert capsys.readouterr().out == "No pending migrations.\n"
    with db.connect() as conn:
        assert conn.execute("SELECT to_regclass('notes'), to_regclass('admin_sessions')").fetchone() == (
            "notes", "admin_sessions",
        )


def test_migration_command_requires_database(monkeypatch):
    monkeypatch.setattr(db, "is_configured", lambda: False)
    with pytest.raises(SystemExit, match="DATABASE_URL is required"):
        main()


def test_migrating_legacy_rows_preserves_reports_and_unknown_users(admin_db):
    with db.connect() as conn:
        conn.execute(users.SCHEMA)
        conn.execute(store.SCHEMA)
        conn.execute("INSERT INTO users (email, password_hash) VALUES ('example@example.test', 'test')")
        conn.execute("""
            INSERT INTO scout_runs (owner, query, share_key, brief)
            VALUES ('example@example.test', 'Test Company', 'test-brief', '{"test": true}')
        """)

    apply_migrations()

    with db.connect() as conn:
        assert conn.execute("SELECT email, status, session_version FROM users").fetchone() == (
            "example@example.test", "active", 1,
        )
        assert conn.execute("SELECT share_key, brief, user_id FROM scout_runs").fetchone() == (
            "test-brief", {"test": True}, None,
        )


def test_concurrent_migrations_apply_once(admin_db):
    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(lambda _: apply_migrations(), range(2)))
    assert sorted(map(len, results)) == [0, len(list(MIGRATIONS.glob("*.sql")))]


def test_failed_migration_rolls_back_and_can_be_retried(admin_db, tmp_path: Path):
    (tmp_path / "000_good.sql").write_text("CREATE TABLE first_table (id int);")
    broken = tmp_path / "001_broken.sql"
    broken.write_text("CREATE TABLE second_table (id int); SELECT 1 / 0;")
    with pytest.raises(MigrationError, match="001_broken.sql failed"):
        apply_migrations(tmp_path)

    with db.connect() as conn:
        assert conn.execute("SELECT version FROM schema_migrations").fetchall() == [("000_good.sql",)]
        assert conn.execute("SELECT to_regclass('second_table')").fetchone() == (None,)
    broken.write_text("CREATE TABLE second_table (id int);")
    assert apply_migrations(tmp_path) == ["001_broken.sql"]
    broken.write_text("CREATE TABLE second_table (id bigint);")
    with pytest.raises(MigrationError, match="differ"):
        apply_migrations(tmp_path)
