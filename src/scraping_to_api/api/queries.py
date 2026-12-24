"""SQL for the read API. Filters are whitelisted and always passed as parameters."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, LiteralString

from psycopg import AsyncConnection, sql

from scraping_to_api.api.schemas import BookSort

BOOK_SORT: dict[BookSort, LiteralString] = {
    BookSort.by_title: "title ASC",
    BookSort.by_title_desc: "title DESC",
    BookSort.by_price: "price ASC",
    BookSort.by_price_desc: "price DESC",
    BookSort.by_rating: "rating ASC",
    BookSort.by_rating_desc: "rating DESC",
    BookSort.by_updated_desc: "updated_at DESC",
}


def like(text: str) -> str:
    """Substring pattern for ILIKE with the user's wildcards escaped."""
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


@dataclass
class Where:
    parts: list[sql.Composable] = field(default_factory=list)
    params: dict[str, Any] = field(default_factory=dict)

    def add(self, clause: LiteralString, **params: Any) -> None:
        self.parts.append(sql.SQL(clause))
        self.params.update(params)

    def sql(self) -> sql.Composable:
        if not self.parts:
            return sql.SQL("")
        return sql.SQL(" WHERE ") + sql.SQL(" AND ").join(self.parts)


async def fetch_page(
    conn: AsyncConnection[dict[str, Any]],
    select: LiteralString,
    where: Where,
    order_by: LiteralString,
    page: int,
    page_size: int,
) -> tuple[list[dict[str, Any]], int]:
    """Rows for one page plus the total count, in one round trip when the page is not empty."""
    source = sql.SQL("(") + sql.SQL(select) + sql.SQL(") page")
    query = sql.SQL(
        "SELECT count(*) OVER () AS total_rows, page.* FROM {source}{where}"
        " ORDER BY {order} LIMIT %(limit)s OFFSET %(offset)s"
    ).format(source=source, where=where.sql(), order=sql.SQL(order_by))
    params = {**where.params, "limit": page_size, "offset": (page - 1) * page_size}
    rows = await (await conn.execute(query, params)).fetchall()
    if rows:
        return rows, int(rows[0]["total_rows"])
    count = sql.SQL("SELECT count(*) AS n FROM {source}{where}").format(
        source=source, where=where.sql()
    )
    total_row = await (await conn.execute(count, where.params)).fetchone()
    return [], int(total_row["n"]) if total_row else 0


BOOKS = (
    "SELECT upc, title, category, price, price_excl_tax, tax, currency, availability,"
    " availability > 0 AS in_stock, rating, review_count, description, image_url, url,"
    " first_seen_at, last_seen_at, updated_at FROM books"
)
QUOTES = (
    "SELECT id, text, author_name, author_slug, tags, sources, url, first_seen_at, updated_at"
    " FROM quotes"
)
AUTHORS = (
    "SELECT a.slug, a.name, a.born_date, a.born_location, a.description, a.url, a.updated_at,"
    " (SELECT count(*) FROM quotes q WHERE q.author_slug = a.slug) AS quote_count"
    " FROM authors a"
)
RUNS = (
    "SELECT *, EXTRACT(EPOCH FROM finished_at - started_at)::float AS duration_seconds,"
    " CASE WHEN finished_at > started_at THEN"
    "  round((pages * 60 / EXTRACT(EPOCH FROM finished_at - started_at))::numeric, 2)::float"
    " END AS pages_per_minute, baseline_rows::float AS baseline_rows"
    " FROM crawl_runs"
)
CATEGORIES = (
    "SELECT category AS name, count(*) AS books, round(avg(price), 2)::float AS average_price"
    " FROM books GROUP BY category ORDER BY category"
)
TAGS = (
    "SELECT tag, count(*) AS quotes FROM quotes, unnest(tags) AS tag"
    " GROUP BY tag ORDER BY count(*) DESC, tag LIMIT %(limit)s"
)
LATEST_RUNS = (
    "SELECT DISTINCT ON (spider) spider, status, finished_at, pages, rows_stored, items_invalid,"
    " spider_errors, baseline_rows::float AS baseline_rows,"
    " low_yield AND NOT accepted AS low_yield,"
    " EXTRACT(EPOCH FROM finished_at)::float AS finished_ts,"
    " EXTRACT(EPOCH FROM finished_at - started_at)::float AS duration_seconds"
    " FROM crawl_runs WHERE status <> 'running' ORDER BY spider, id DESC"
)
TABLE_ROWS = (
    "SELECT 'books' AS name, count(*) AS n FROM books UNION ALL"
    " SELECT 'quotes', count(*) FROM quotes UNION ALL"
    " SELECT 'authors', count(*) FROM authors UNION ALL"
    " SELECT 'validation_errors', count(*) FROM validation_errors"
)
