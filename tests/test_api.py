"""Read API against a database filled from the saved pages."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from psycopg import sql

from conftest import BOOKS_SITE, QUOTES_SITE, html_response
from scraping_to_api.api import queries
from scraping_to_api.api.app import create_app
from scraping_to_api.models import MODELS
from scraping_to_api.runs import RunCounters, accept_run, finish_run, start_run
from scraping_to_api.spiders.books import parse_book
from scraping_to_api.spiders.quotes import parse_author, parse_quotes
from scraping_to_api.store import upsert
from test_runs import settings

pytestmark = pytest.mark.db
OPENAPI = Path(__file__).parent.parent / "docs" / "openapi.json"


def store(db: Any, item: dict[str, Any], run: int) -> None:
    raw = dict(item)
    upsert(db, MODELS[raw.pop("kind")].model_validate(raw), run)


@pytest.fixture
def seeded(db: Any) -> Any:
    run = start_run(db, "books")
    for page in sorted((BOOKS_SITE / "catalogue").glob("*_*/index.html")):
        url = f"https://books.toscrape.com/catalogue/{page.parent.name}/index.html"
        store(db, parse_book(html_response(page, url)), run)
    finish_run(db, run, "books", RunCounters(pages=42, inserted=40), "finished", settings())
    run = start_run(db, "quotes")
    for path, url in (
        (QUOTES_SITE / "index.html", "/"),
        (QUOTES_SITE / "page" / "2" / "index.html", "/page/2/"),
    ):
        for item in parse_quotes(
            html_response(path, "https://quotes.toscrape.com" + url), "quotes"
        ):
            store(db, item, run)
    for page in sorted((QUOTES_SITE / "author").glob("*/index.html")):
        url = f"https://quotes.toscrape.com/author/{page.parent.name}/"
        store(db, parse_author(html_response(page, url)), run)
    finish_run(db, run, "quotes", RunCounters(pages=20, inserted=20), "finished", settings())
    return db


@pytest.fixture
def client(seeded: Any) -> Iterator[TestClient]:
    with TestClient(create_app()) as test_client:
        yield test_client


def test_books_list_is_paginated(client: TestClient) -> None:
    body = client.get("/v1/books", params={"page_size": 15}).json()
    assert (body["total"], body["page"], body["page_size"], body["pages"]) == (40, 1, 15, 3)
    assert len(body["items"]) == 15
    titles = [b["title"] for b in body["items"]]
    assert titles == sorted(titles)
    last = client.get("/v1/books", params={"page_size": 15, "page": 3}).json()
    assert len(last["items"]) == 10
    beyond = client.get("/v1/books", params={"page_size": 15, "page": 4}).json()
    assert beyond["items"] == [] and beyond["total"] == 40


def test_books_filters_combine(client: TestClient) -> None:
    body = client.get(
        "/v1/books", params={"min_price": 20, "max_price": 40, "min_rating": 4, "sort": "-price"}
    ).json()
    prices = [b["price"] for b in body["items"]]
    assert body["total"] == len(prices) > 0
    assert prices == sorted(prices, reverse=True)
    assert all(20 <= p <= 40 for p in prices)
    assert all(b["rating"] >= 4 for b in body["items"])


def test_books_search_and_category(client: TestClient) -> None:
    body = client.get("/v1/books", params={"q": "attic"}).json()
    assert [b["upc"] for b in body["items"]] == ["a897fe39b1053632"]
    poetry = client.get("/v1/books", params={"category": "POETRY"}).json()
    assert poetry["total"] >= 1 and all(b["category"] == "Poetry" for b in poetry["items"])
    wildcard = client.get("/v1/books", params={"q": "%_"}).json()
    assert wildcard["total"] == 0


def test_price_bounds_are_inclusive(client: TestClient) -> None:
    params = {"min_price": 51.77, "max_price": 51.77}
    body = client.get("/v1/books", params=params).json()
    assert "a897fe39b1053632" in [b["upc"] for b in body["items"]]
    assert {b["price"] for b in body["items"]} == {51.77}


@pytest.mark.parametrize(
    ("path", "params", "index"),
    [
        ("/v1/books", {"category": "Poetry"}, "books_category_lower"),
        ("/v1/books", {"min_price": 58}, "books_price"),
        ("/v1/books", {"max_price": 11}, "books_price"),
        ("/v1/quotes", {"tag": "love"}, "quotes_tags"),
    ],
)
def test_filters_can_use_their_index(
    client: TestClient,
    seeded: Any,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
    params: dict[str, Any],
    index: str,
) -> None:
    """PostgreSQL reads tables this small in full, so the plan is made with that switched off."""
    captured: list[Any] = []

    async def capture(conn: Any, select: Any, where: Any, *_: Any) -> tuple[list[Any], int]:
        captured.append((sql.SQL(select), where))
        return [], 0

    monkeypatch.setattr(queries, "fetch_page", capture)
    assert client.get(path, params=params).status_code == 200
    ((select, where),) = captured
    statement = sql.SQL("EXPLAIN SELECT * FROM ({}) page{}").format(select, where.sql())
    with seeded.transaction():
        seeded.execute("SET LOCAL enable_seqscan = off")
        plan = "\n".join(row[0] for row in seeded.execute(statement, where.params))
    assert f"on {index}" in plan or f"using {index}" in plan, plan


def test_book_detail_and_404(client: TestClient) -> None:
    book = client.get("/v1/books/a897fe39b1053632").json()
    assert book["title"] == "A Light in the Attic"
    assert book["price"] == 51.77
    assert book["in_stock"] is True
    assert book["description"].startswith("It's hard to imagine")
    assert client.get("/v1/books/0000000000000000").status_code == 404
    assert client.get("/v1/books/not-a-upc").status_code == 422


def test_categories(client: TestClient) -> None:
    categories = client.get("/v1/categories").json()
    assert sum(c["books"] for c in categories) == 40
    assert {"name", "books", "average_price"} <= set(categories[0])


def test_quotes_filters(client: TestClient) -> None:
    body = client.get("/v1/quotes").json()
    assert body["total"] == 20
    einstein = client.get("/v1/quotes", params={"author": "Albert-Einstein"}).json()
    assert einstein["total"] >= 1
    assert all(q["author"]["slug"] == "Albert-Einstein" for q in einstein["items"])
    tagged = client.get("/v1/quotes", params={"tag": "Inspirational"}).json()
    assert tagged["total"] >= 1 and all("inspirational" in q["tags"] for q in tagged["items"])
    assert client.get("/v1/quotes", params={"source": "quotes_js"}).json()["total"] == 0
    found = client.get("/v1/quotes", params={"q": "miracle"}).json()
    assert found["total"] == 1
    quote_id = found["items"][0]["id"]
    assert client.get(f"/v1/quotes/{quote_id}").json()["id"] == quote_id
    assert client.get("/v1/quotes/" + "0" * 24).status_code == 404
    assert client.get("/v1/quotes", params={"source": "other"}).status_code == 422


def test_authors_and_tags(client: TestClient) -> None:
    authors = client.get("/v1/authors", params={"page_size": 100}).json()
    assert authors["total"] == len(list((QUOTES_SITE / "author").glob("*/index.html")))
    einstein = client.get("/v1/authors/Albert-Einstein").json()
    assert einstein["born_date"] == "1879-03-14"
    assert einstein["quote_count"] >= 1
    assert client.get("/v1/authors", params={"q": "einst"}).json()["total"] == 1
    assert client.get("/v1/authors/Nobody-Here").status_code == 404
    tags = client.get("/v1/tags", params={"limit": 5}).json()
    assert len(tags) == 5
    assert tags[0]["quotes"] >= tags[-1]["quotes"]


def test_runs(client: TestClient) -> None:
    runs = client.get("/v1/runs").json()
    assert [r["spider"] for r in runs["items"]] == ["quotes", "books"]
    assert runs["items"][1]["rows_stored"] == 40
    assert runs["items"][1]["pages_per_minute"] is not None
    assert (
        client.get("/v1/runs", params={"spider": "books", "low_yield": False}).json()["total"] == 1
    )
    assert client.get("/v1/runs", params={"status": "running"}).json()["total"] == 0


def test_validation_errors_are_422(client: TestClient) -> None:
    assert client.get("/v1/books", params={"page_size": 101}).status_code == 422
    assert client.get("/v1/books", params={"min_rating": 6}).status_code == 422
    assert client.get("/v1/books", params={"sort": "drop table"}).status_code == 422


def test_metrics(client: TestClient) -> None:
    client.get("/v1/books")
    text = client.get("/metrics").text
    assert 'scrape_last_run_rows{spider="books"} 40.0' in text
    assert 'scrape_last_run_low_yield{spider="books"} 0.0' in text
    assert 'scrape_last_run_success{spider="quotes"} 1.0' in text
    assert 'scrape_last_run_baseline_rows{spider="books"} NaN' in text
    assert 'scrape_last_run_spider_errors{spider="books"} 0.0' in text
    assert 'scrape_table_rows{table="books"} 40.0' in text
    assert 'api_request_duration_seconds_count{method="GET",route="/v1/books",status="200"}' in text


def test_accepted_run_ends_the_low_yield_metric(client: TestClient, seeded: Any) -> None:
    metric = 'scrape_last_run_low_yield{spider="books"}'
    run = start_run(seeded, "books")
    finish_run(seeded, run, "books", RunCounters(pages=3, inserted=3), "finished", settings())
    assert f"{metric} 1.0" in client.get("/metrics").text
    assert accept_run(seeded, "books") == (run, 3)
    assert f"{metric} 0.0" in client.get("/metrics").text
    newest = client.get("/v1/runs").json()["items"][0]
    assert (newest["low_yield"], newest["accepted"]) == (True, True)


def test_health(client: TestClient) -> None:
    assert client.get("/health").json() == {"status": "ok", "database": "ok"}


def test_health_reports_unreachable_database(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DB_PORT", "1")
    with TestClient(create_app()) as broken:
        response = broken.get("/health")
    assert response.status_code == 503
    assert response.json()["database"] == "unreachable"


def test_committed_openapi_schema_is_current() -> None:
    current = json.loads(json.dumps(create_app().openapi()))
    assert json.loads(OPENAPI.read_text(encoding="utf-8")) == current, (
        "docs/openapi.json is stale: run `python -m scraping_to_api openapi docs/openapi.json`"
    )
