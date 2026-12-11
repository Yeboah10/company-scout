"""Apply checked-in PostgreSQL migrations. Run with python -m backend.migrate."""

import hashlib
from pathlib import Path

import psycopg

from backend.services import db

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"
LOCK_ID = 4762090133586614


class MigrationError(Exception):
    pass


def apply_migrations(directory: Path = MIGRATIONS) -> list[str]:
    files = sorted(directory.glob("[0-9][0-9][0-9]_*.sql"))
    if not files or [file.name[:3] for file in files] != [
        f"{number:03d}" for number in range(len(files))
    ]:
        raise MigrationError("Migration numbers must be consecutive and unique, starting at 000.")
    if not db.is_configured():
        raise MigrationError("DATABASE_URL is required.")

    migrations = {file.name: file.read_bytes().replace(b"\r\n", b"\n") for file in files}
    checksums = {name: hashlib.sha256(sql).hexdigest() for name, sql in migrations.items()}
    applied = []
    with db.connect() as conn:
        conn.autocommit = True
        conn.execute("SET statement_timeout = '60s'")
        conn.execute("SELECT pg_advisory_lock(%s)", (LOCK_ID,))
        conn.execute("""
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version TEXT PRIMARY KEY,
                checksum TEXT NOT NULL,
                applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        existing = conn.execute("SELECT version, checksum FROM schema_migrations ORDER BY version").fetchall()
        if existing != list(checksums.items())[:len(existing)]:
            raise MigrationError("Applied migrations differ from the checked-in files.")
        for name in list(migrations)[len(existing):]:
            try:
                with conn.transaction():
                    conn.execute(migrations[name].decode("utf-8"))
                    conn.execute(
                        "INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s)",
                        (name, checksums[name]),
                    )
            except psycopg.Error as exc:
                raise MigrationError(f"{name} failed (SQLSTATE {exc.sqlstate or 'unknown'}).") from None
            applied.append(name)
    return applied


def main() -> None:
    try:
        applied = apply_migrations()
    except MigrationError as exc:
        raise SystemExit(str(exc)) from None
    except psycopg.Error:
        raise SystemExit("Could not connect to PostgreSQL or obtain the migration lock.") from None
    print("Applied " + ", ".join(applied) if applied else "No pending migrations.")


if __name__ == "__main__":
    main()
