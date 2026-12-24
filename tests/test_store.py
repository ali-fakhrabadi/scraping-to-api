"""Pipelines and upserts against a real PostgreSQL."""

from __future__ import annotations

from typing import Any

import pytest
from scrapy import Spider
from scrapy.exceptions import DropItem
from scrapy.utils.test import get_crawler

from scraping_to_api.crawl.pipelines import (
    DeduplicationPipeline,
    PostgresPipeline,
    ValidationPipeline,
)
from scraping_to_api.models import Book, Quote
from scraping_to_api.runs import start_run
from scraping_to_api.store import upsert
from test_models import BOOK

pytestmark = pytest.mark.db


def quote(source: str, **extra: Any) -> Quote:
    return Quote.model_validate(
        {
            "text": "“A quote.”",
            "author_name": "Jane Austen",
            "tags": ["life"],
            "source": source,
            "url": f"https://quotes.toscrape.com/{source}/",
            **extra,
        }
    )


def test_upsert_reports_inserted_unchanged_updated(db: Any) -> None:
    run = start_run(db, "books")
    assert upsert(db, Book.model_validate(BOOK), run) == "inserted"
    assert upsert(db, Book.model_validate(BOOK), run) == "unchanged"
    cheaper = {**BOOK, "price": "£40.00", "price_excl_tax": "£40.00"}
    assert upsert(db, Book.model_validate(cheaper), run) == "updated"
    price, count = db.execute("SELECT price, count(*) OVER () FROM books").fetchone()
    assert (str(price), count) == ("40.00", 1)


def test_unchanged_row_keeps_updated_at(db: Any) -> None:
    upsert(db, Book.model_validate(BOOK), None)
    before = db.execute("SELECT updated_at, last_seen_at FROM books").fetchone()
    upsert(db, Book.model_validate(BOOK), None)
    after = db.execute("SELECT updated_at, last_seen_at FROM books").fetchone()
    assert after[0] == before[0]
    assert after[1] > before[1]


def test_same_quote_from_both_spiders_is_one_row_with_both_sources(db: Any) -> None:
    assert upsert(db, quote("quotes"), None) == "inserted"
    assert upsert(db, quote("quotes_js"), None) == "unchanged"
    assert upsert(db, quote("quotes"), None) == "unchanged"
    rows = db.execute("SELECT sources FROM quotes").fetchall()
    assert rows == [(["quotes", "quotes_js"],)]


def make_pipelines(db: Any, spider_name: str = "books") -> tuple[Any, ...]:
    crawler = get_crawler(Spider)
    spider = Spider(name=spider_name)
    crawler.spider = spider
    assert crawler.stats is not None
    crawler.stats.set_value("run/id", start_run(db, spider_name))
    pipes = (
        ValidationPipeline.from_crawler(crawler),
        DeduplicationPipeline.from_crawler(crawler),
        PostgresPipeline.from_crawler(crawler),
    )
    for pipe in pipes:
        pipe.open_spider()
    return crawler, spider, pipes


def run_item(pipes: tuple[Any, ...], spider: Spider, item: dict[str, Any]) -> dict[str, Any]:
    for pipe in pipes:
        item = pipe.process_item(item)
    return item


def test_pipelines_validate_deduplicate_and_store(db: Any) -> None:
    crawler, spider, pipes = make_pipelines(db)
    good = {"kind": "book", **BOOK}
    bad = {"kind": "book", **BOOK, "upc": "XYZ", "rating": "lots"}
    run_item(pipes, spider, dict(good))
    with pytest.raises(DropItem, match="duplicate book a897fe39b1053632"):
        run_item(pipes, spider, dict(good))
    with pytest.raises(DropItem, match="invalid book .*upc.*rating"):
        run_item(pipes, spider, dict(bad))
    with pytest.raises(DropItem, match="invalid item"):
        run_item(pipes, spider, {"url": "https://x.example/"})
    for pipe in pipes:
        if hasattr(pipe, "close_spider"):
            pipe.close_spider()

    stats = crawler.stats.get_stats()
    assert stats["db/inserted"] == 1
    assert stats["pipeline/duplicates"] == 1
    assert stats["pipeline/invalid"] == 2
    errors = db.execute(
        "SELECT kind, url, errors, raw, spider FROM validation_errors ORDER BY id"
    ).fetchall()
    assert [e[0] for e in errors] == ["book", "unknown"]
    assert {e[4] for e in errors} == {"books"}
    assert {e["loc"][0] for e in errors[0][2]} == {"upc", "rating"}
    assert errors[0][3]["upc"] == "XYZ"
    assert db.execute("SELECT count(*) FROM books").fetchone()[0] == 1


def test_api_role_can_only_read(db: Any) -> None:
    exists = db.execute("SELECT 1 FROM pg_roles WHERE rolname = 'api_reader'").fetchone()
    if not exists:
        pytest.skip("api_reader role not created in this database")
    for table in ("books", "quotes", "authors", "crawl_runs", "validation_errors"):
        can = db.execute(
            "SELECT has_table_privilege('api_reader', %s, 'SELECT'),"
            " has_table_privilege('api_reader', %s, 'INSERT'),"
            " has_table_privilege('api_reader', %s, 'UPDATE'),"
            " has_table_privilege('api_reader', %s, 'DELETE')",
            (table,) * 4,
        ).fetchone()
        assert can == (True, False, False, False), table


@pytest.mark.db
def test_crawler_role_can_write_rows_but_not_remove_them(db: Any) -> None:
    def allowed(table: str) -> set[str]:
        privileges = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE")
        query = "SELECT has_table_privilege('crawler', %s, %s)"
        return {p for p in privileges if db.execute(query, (table, p)).fetchone()[0]}

    for table in ("crawl_runs", "books", "authors", "quotes", "validation_errors"):
        assert allowed(table) == {"SELECT", "INSERT", "UPDATE"}
    assert allowed("schema_migrations") == set()
    schema = db.execute("SELECT has_schema_privilege('crawler', 'public', 'CREATE')").fetchone()
    assert schema == (False,)
