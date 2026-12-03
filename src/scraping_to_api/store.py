"""Upserts with change detection: each write reports inserted, updated or unchanged."""

from __future__ import annotations

from typing import Any, Literal

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from scraping_to_api.models import Author, Book, Quote, Record

Outcome = Literal["inserted", "updated", "unchanged"]

BOOK_COLUMNS = (
    "upc", "title", "category", "price", "price_excl_tax", "tax", "currency", "availability",
    "rating", "review_count", "description", "image_url", "url", "content_hash",
)  # fmt: skip
AUTHOR_COLUMNS = (
    "slug", "name", "born_date", "born_location", "description", "url", "content_hash",
)  # fmt: skip
QUOTE_COLUMNS = (
    "id", "text", "author_name", "author_slug", "tags", "sources", "url", "content_hash",
)  # fmt: skip


def _upsert_sql(table: str, key: str, columns: tuple[str, ...]) -> sql.Composed:
    """INSERT ... ON CONFLICT DO UPDATE that also returns the row's previous content hash.

    The CTE reads the row as it was before the statement, so comparing its hash with the new
    one tells an update from a no-op without a second round trip.
    """
    t, k = sql.Identifier(table), sql.Identifier(key)
    updates = [
        sql.SQL("{c} = EXCLUDED.{c}").format(c=sql.Identifier(c))
        for c in columns
        if c not in (key, "sources")
    ]
    if "sources" in columns:
        updates.append(
            sql.SQL(
                "sources = ARRAY(SELECT DISTINCT s FROM unnest({t}.sources || EXCLUDED.sources) s"
                " ORDER BY s)"
            ).format(t=t)
        )
    return sql.SQL(
        "WITH old AS (SELECT content_hash FROM {t} WHERE {k} = %(key)s) "
        "INSERT INTO {t} ({cols}, first_run_id, last_run_id) "
        "VALUES ({vals}, %(run_id)s, %(run_id)s) "
        "ON CONFLICT ({k}) DO UPDATE SET {updates}, "
        "last_seen_at = now(), last_run_id = EXCLUDED.last_run_id, "
        "updated_at = CASE WHEN {t}.content_hash IS DISTINCT FROM EXCLUDED.content_hash "
        "THEN now() ELSE {t}.updated_at END "
        "RETURNING (SELECT content_hash FROM old)"
    ).format(
        t=t,
        k=k,
        cols=sql.SQL(", ").join(map(sql.Identifier, columns)),
        vals=sql.SQL(", ").join(sql.Placeholder(c) for c in columns),
        updates=sql.SQL(", ").join(updates),
    )


UPSERTS: dict[type[Record], tuple[sql.Composed, str]] = {
    Book: (_upsert_sql("books", "upc", BOOK_COLUMNS), "upc"),
    Author: (_upsert_sql("authors", "slug", AUTHOR_COLUMNS), "slug"),
    Quote: (_upsert_sql("quotes", "id", QUOTE_COLUMNS), "id"),
}


def record_params(record: Record) -> dict[str, Any]:
    params = record.row()
    if isinstance(record, Quote):
        params["sources"] = [params.pop("source")]
    if isinstance(record, Book):
        params.pop("in_stock", None)
    return params


def upsert(conn: psycopg.Connection[Any], record: Record, run_id: int | None) -> Outcome:
    statement, key = UPSERTS[type(record)]
    params = record_params(record)
    params["key"] = params[key]
    params["run_id"] = run_id
    row = conn.execute(statement, params).fetchone()
    old_hash = row[0] if row else None
    if old_hash is None:
        return "inserted"
    return "unchanged" if old_hash == params["content_hash"] else "updated"


def save_validation_error(
    conn: psycopg.Connection[Any],
    *,
    run_id: int | None,
    spider: str,
    kind: str,
    url: str | None,
    errors: list[dict[str, Any]],
    raw: dict[str, Any],
) -> None:
    conn.execute(
        "INSERT INTO validation_errors (run_id, spider, kind, url, errors, raw)"
        " VALUES (%s, %s, %s, %s, %s, %s)",
        (run_id, spider, kind, url, Jsonb(errors), Jsonb(raw)),
    )
