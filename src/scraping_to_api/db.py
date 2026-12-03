"""Database connections and forward-only SQL migrations."""

from __future__ import annotations

import logging
from importlib import resources

import psycopg

from scraping_to_api.config import DatabaseSettings

log = logging.getLogger(__name__)

# Any constant works; it only has to be the same for every process that migrates.
MIGRATION_LOCK = 7_310_412


def connect(
    settings: DatabaseSettings | None = None,
    *,
    autocommit: bool = True,
    application_name: str = "scraping-to-api",
) -> psycopg.Connection[tuple[object, ...]]:
    settings = settings or DatabaseSettings.from_env()
    return psycopg.connect(settings.conninfo(application_name), autocommit=autocommit)


def migration_files() -> list[tuple[str, str]]:
    folder = resources.files("scraping_to_api") / "migrations"
    files = sorted(entry.name for entry in folder.iterdir() if entry.name.endswith(".sql"))
    return [(name, (folder / name).read_text(encoding="utf-8")) for name in files]


def migrate(conn: psycopg.Connection[tuple[object, ...]]) -> list[str]:
    """Apply pending migrations in order, each in its own transaction. Returns the applied names."""
    applied: list[str] = []
    conn.execute("SELECT pg_advisory_lock(%s)", (MIGRATION_LOCK,))
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            " name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        done = {row[0] for row in conn.execute("SELECT name FROM schema_migrations")}
        for name, sql in migration_files():
            if name in done:
                continue
            with conn.transaction():
                conn.execute(sql.encode("utf-8"))
                conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (name,))
            log.info("applied migration %s", name)
            applied.append(name)
    finally:
        conn.execute("SELECT pg_advisory_unlock(%s)", (MIGRATION_LOCK,))
    return applied
