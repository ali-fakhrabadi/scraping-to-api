"""Shared fixtures: saved pages, a local copy of the sites, and a clean test database."""

from __future__ import annotations

import http.server
import json
import os
import shutil
import threading
from collections.abc import Callable, Iterator
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from scrapy.http import HtmlResponse, Request

FIXTURES = Path(__file__).parent / "fixtures"
SITES = FIXTURES / "sites"
BOOKS_SITE = SITES / "books.toscrape.com"
QUOTES_SITE = SITES / "quotes.toscrape.com"
TABLES = ("validation_errors", "quotes", "authors", "books", "crawl_runs")


def html_response(path: Path, url: str, meta: dict[str, Any] | None = None) -> HtmlResponse:
    """A Scrapy response built from a saved page, as if it had been downloaded from ``url``."""
    return HtmlResponse(
        url=url,
        body=path.read_bytes(),
        encoding="utf-8",
        request=Request(url, meta=meta or {}),
    )


# --- local copy of the sites -----------------------------------------------------------------


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args: Any, unavailable: str | None = None, **kwargs: Any) -> None:
        self.unavailable = unavailable
        super().__init__(*args, **kwargs)

    def do_GET(self) -> None:
        if self.path == self.unavailable:
            self.send_error(503)
        else:
            super().do_GET()

    def log_message(self, format: str, *args: Any) -> None:
        pass


class Site:
    def __init__(self, root: Path, unavailable: str | None = None) -> None:
        handler = partial(QuietHandler, directory=str(root), unavailable=unavailable)
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def serve() -> Iterator[Callable[..., Site]]:
    sites: list[Site] = []

    def start(root: Path, unavailable: str | None = None) -> Site:
        site = Site(root, unavailable)
        sites.append(site)
        return site

    yield start
    for site in sites:
        site.close()


@pytest.fixture
def changed_books_site(tmp_path: Path) -> Path:
    """The books site after a redesign: listing cards renamed, so the old selector finds none."""
    root = tmp_path / "books-redesigned"
    shutil.copytree(BOOKS_SITE, root)
    for page in (root / "catalogue").glob("page-*.html"):
        html = page.read_text(encoding="utf-8")
        page.write_text(html.replace("product_pod", "product-card"), encoding="utf-8")
    return root


class Webhook:
    """Captures JSON POSTs, like an alert receiver would."""

    def __init__(self) -> None:
        self.received: list[dict[str, Any]] = []
        received = self.received

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                received.append(json.loads(self.rfile.read(length)))
                self.send_response(204)
                self.end_headers()

            def log_message(self, format: str, *args: Any) -> None:
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/alert"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def webhook() -> Iterator[Webhook]:
    hook = Webhook()
    yield hook
    hook.close()


# --- database --------------------------------------------------------------------------------


def database_configured() -> bool:
    return bool(os.environ.get("DB_HOST"))


@pytest.fixture(scope="session")
def migrated() -> None:
    if not database_configured():
        pytest.skip("DB_HOST is not set; integration tests need PostgreSQL")
    from scraping_to_api.db import connect, migrate

    with connect() as conn:
        migrate(conn)


@pytest.fixture
def db(migrated: None) -> Iterator[Any]:
    """An autocommit connection to an emptied test database."""
    from scraping_to_api.db import connect

    with connect() as conn:
        conn.execute(f"TRUNCATE {', '.join(TABLES)} RESTART IDENTITY CASCADE")
        yield conn


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if database_configured():
        return
    skip = pytest.mark.skip(reason="DB_HOST is not set; integration tests need PostgreSQL")
    for item in items:
        if "db" in item.keywords or "e2e" in item.keywords:
            item.add_marker(skip)
