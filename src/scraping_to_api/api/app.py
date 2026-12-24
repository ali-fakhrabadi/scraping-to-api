"""FastAPI read API over the scraped data. Read-only; connects as a SELECT-only role."""

from __future__ import annotations

import logging
import math
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request, Response
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST
from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from scraping_to_api import __version__
from scraping_to_api.api import queries as q
from scraping_to_api.api import schemas as s
from scraping_to_api.api.metrics import REQUEST_LATENCY, render
from scraping_to_api.config import DatabaseSettings, env_int

log = logging.getLogger(__name__)

DESCRIPTION = """
Read API over data collected by scheduled, polite crawls of the scraping sandboxes
[books.toscrape.com](https://books.toscrape.com) and
[quotes.toscrape.com](https://quotes.toscrape.com) (static and JavaScript-rendered pages).

* Every list endpoint is paginated (`page`, `page_size` up to 100) and returns `total`.
* `/v1/runs` shows each crawl: pages, rows inserted / updated / unchanged, validation
  failures, and whether the low-yield alert fired.
* `/metrics` serves Prometheus metrics.
"""

TAGS_METADATA = [
    {"name": "books", "description": "Books from books.toscrape.com."},
    {"name": "quotes", "description": "Quotes, authors and tags from quotes.toscrape.com."},
    {"name": "crawls", "description": "Crawl run history."},
    {"name": "operations", "description": "Health and metrics."},
]

Conn = AsyncConnection[dict[str, Any]]
PageNo = Annotated[int, Query(ge=1, le=10_000, description="1-based page number.")]
PageSize = Annotated[int, Query(ge=1, le=100, description="Rows per page (max 100).")]


async def connection(request: Request) -> AsyncIterator[Conn]:
    pool: AsyncConnectionPool[Conn] = request.app.state.pool
    async with pool.connection() as conn:
        yield conn


Db = Annotated[Conn, Depends(connection)]


def page_of(rows: list[dict[str, Any]], total: int, page: int, size: int) -> dict[str, Any]:
    return {
        "items": rows,
        "total": total,
        "page": page,
        "page_size": size,
        "pages": math.ceil(total / size) if total else 0,
    }


def quote_out(row: dict[str, Any]) -> dict[str, Any]:
    return {**row, "author": {"name": row["author_name"], "slug": row["author_slug"]}}


def create_app(pool: AsyncConnectionPool[Conn] | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        own = pool is None
        app.state.pool = pool or AsyncConnectionPool(
            DatabaseSettings.from_env().conninfo("api"),
            min_size=env_int("DB_POOL_MIN", 2),
            max_size=env_int("DB_POOL_MAX", 10),
            kwargs={"autocommit": True, "row_factory": dict_row},
            open=False,
        )
        if own:
            await app.state.pool.open(wait=False)
        try:
            yield
        finally:
            if own:
                await app.state.pool.close()

    app = FastAPI(
        title="Scraping-to-API",
        version=__version__,
        description=DESCRIPTION,
        openapi_tags=TAGS_METADATA,
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def timing(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        started = time.perf_counter()
        response = await call_next(request)
        route = getattr(request.scope.get("route"), "path", "unmatched")
        REQUEST_LATENCY.labels(request.method, route, str(response.status_code)).observe(
            time.perf_counter() - started
        )
        return response

    # Books ---------------------------------------------------------------------------------

    @app.get("/v1/books", response_model=s.Page[s.BookSummary], tags=["books"])
    async def list_books(
        db: Db,
        page: PageNo = 1,
        page_size: PageSize = 20,
        category: Annotated[str | None, Query(description="Exact category, any case.")] = None,
        q_: Annotated[
            str | None,
            Query(alias="q", min_length=2, max_length=100, description="Title contains."),
        ] = None,
        min_price: Annotated[float | None, Query(ge=0)] = None,
        max_price: Annotated[float | None, Query(ge=0)] = None,
        min_rating: Annotated[int | None, Query(ge=1, le=5)] = None,
        in_stock: bool | None = None,
        sort: s.BookSort = s.BookSort.by_title,
    ) -> dict[str, Any]:
        """Books with filters, sorting and pagination."""
        where = q.Where()
        if category:
            where.add("lower(category) = lower(%(category)s)", category=category)
        if q_:
            where.add("title ILIKE %(q)s", q=q.like(q_))
        if min_price is not None:
            where.add("price >= %(min_price)s::numeric", min_price=min_price)
        if max_price is not None:
            where.add("price <= %(max_price)s::numeric", max_price=max_price)
        if min_rating is not None:
            where.add("rating >= %(min_rating)s", min_rating=min_rating)
        if in_stock is not None:
            where.add("in_stock = %(in_stock)s", in_stock=in_stock)
        order = q.BOOK_SORT[sort] + ", upc"
        rows, total = await q.fetch_page(db, q.BOOKS, where, order, page, page_size)
        return page_of(rows, total, page, page_size)

    @app.get(
        "/v1/books/{upc}",
        response_model=s.Book,
        tags=["books"],
        responses={404: {"description": "No book with this UPC."}},
    )
    async def get_book(
        db: Db, upc: Annotated[str, Path(pattern=r"^[0-9a-f]{16}$")]
    ) -> dict[str, Any]:
        row = await (await db.execute(q.BOOKS + " WHERE upc = %s", (upc,))).fetchone()
        if row is None:
            raise HTTPException(404, "book not found")
        return row

    @app.get("/v1/categories", response_model=list[s.Category], tags=["books"])
    async def list_categories(db: Db) -> list[dict[str, Any]]:
        """Every category with its number of books and average price."""
        return await (await db.execute(q.CATEGORIES)).fetchall()

    # Quotes --------------------------------------------------------------------------------

    @app.get("/v1/quotes", response_model=s.Page[s.Quote], tags=["quotes"])
    async def list_quotes(
        db: Db,
        page: PageNo = 1,
        page_size: PageSize = 20,
        author: Annotated[
            str | None, Query(description="Author slug, e.g. Albert-Einstein.")
        ] = None,
        tag: Annotated[str | None, Query(max_length=60)] = None,
        q_: Annotated[
            str | None, Query(alias="q", min_length=2, max_length=100, description="Text contains.")
        ] = None,
        source: Annotated[
            str | None, Query(pattern="^(quotes|quotes_js)$", description="Spider that saw it.")
        ] = None,
    ) -> dict[str, Any]:
        """Quotes with filters and pagination, oldest first."""
        where = q.Where()
        if author:
            where.add("author_slug = %(author)s", author=author)
        if tag:
            where.add("tags @> ARRAY[%(tag)s]::text[]", tag=tag.lower())
        if q_:
            where.add("text ILIKE %(q)s", q=q.like(q_))
        if source:
            where.add("%(source)s = ANY(sources)", source=source)
        rows, total = await q.fetch_page(db, q.QUOTES, where, "first_seen_at, id", page, page_size)
        return page_of([quote_out(r) for r in rows], total, page, page_size)

    @app.get(
        "/v1/quotes/{quote_id}",
        response_model=s.Quote,
        tags=["quotes"],
        responses={404: {"description": "No quote with this id."}},
    )
    async def get_quote(
        db: Db, quote_id: Annotated[str, Path(pattern=r"^[0-9a-f]{24}$")]
    ) -> dict[str, Any]:
        row = await (await db.execute(q.QUOTES + " WHERE id = %s", (quote_id,))).fetchone()
        if row is None:
            raise HTTPException(404, "quote not found")
        return quote_out(row)

    @app.get("/v1/authors", response_model=s.Page[s.AuthorSummary], tags=["quotes"])
    async def list_authors(
        db: Db,
        page: PageNo = 1,
        page_size: PageSize = 20,
        q_: Annotated[
            str | None, Query(alias="q", min_length=2, max_length=100, description="Name contains.")
        ] = None,
    ) -> dict[str, Any]:
        where = q.Where()
        if q_:
            where.add("name ILIKE %(q)s", q=q.like(q_))
        rows, total = await q.fetch_page(db, q.AUTHORS, where, "name, slug", page, page_size)
        return page_of(rows, total, page, page_size)

    @app.get(
        "/v1/authors/{slug}",
        response_model=s.Author,
        tags=["quotes"],
        responses={404: {"description": "No author with this slug."}},
    )
    async def get_author(
        db: Db, slug: Annotated[str, Path(pattern=r"^[A-Za-z0-9-]{1,200}$")]
    ) -> dict[str, Any]:
        row = await (await db.execute(q.AUTHORS + " WHERE a.slug = %s", (slug,))).fetchone()
        if row is None:
            raise HTTPException(404, "author not found")
        return row

    @app.get("/v1/tags", response_model=list[s.Tag], tags=["quotes"])
    async def list_tags(
        db: Db, limit: Annotated[int, Query(ge=1, le=500)] = 50
    ) -> list[dict[str, Any]]:
        """Most used tags first."""
        return await (await db.execute(q.TAGS, {"limit": limit})).fetchall()

    # Crawls and operations -----------------------------------------------------------------

    @app.get("/v1/runs", response_model=s.Page[s.Run], tags=["crawls"])
    async def list_runs(
        db: Db,
        page: PageNo = 1,
        page_size: PageSize = 20,
        spider: Annotated[str | None, Query(pattern="^(books|quotes|quotes_js)$")] = None,
        status: Annotated[str | None, Query(pattern="^(running|finished|failed)$")] = None,
        low_yield: bool | None = None,
    ) -> dict[str, Any]:
        """Crawl runs, newest first."""
        where = q.Where()
        if spider:
            where.add("spider = %(spider)s", spider=spider)
        if status:
            where.add("status = %(status)s", status=status)
        if low_yield is not None:
            where.add("low_yield = %(low_yield)s", low_yield=low_yield)
        rows, total = await q.fetch_page(db, q.RUNS, where, "id DESC", page, page_size)
        return page_of(rows, total, page, page_size)

    @app.get(
        "/health",
        response_model=s.Health,
        tags=["operations"],
        responses={503: {"model": s.Health, "description": "The database is unreachable."}},
    )
    async def health(request: Request) -> Any:
        try:
            async with request.app.state.pool.connection(timeout=3) as conn:
                await conn.execute("SELECT 1")
        except Exception:  # any failure means "not healthy"
            log.warning("health check: database unreachable", exc_info=True)
            return JSONResponse({"status": "degraded", "database": "unreachable"}, 503)
        return {"status": "ok", "database": "ok"}

    @app.get("/metrics", tags=["operations"], response_class=Response)
    async def metrics(db: Db) -> Response:
        """Prometheus metrics: request latency, last run per spider, rows per table."""
        runs = await (await db.execute(q.LATEST_RUNS)).fetchall()
        tables = await (await db.execute(q.TABLE_ROWS)).fetchall()
        return Response(render(runs, tables), media_type=CONTENT_TYPE_LATEST)

    return app


app = create_app()
