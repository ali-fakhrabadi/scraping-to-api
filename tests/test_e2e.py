"""Real crawls (`python -m scraping_to_api crawl ...` in a subprocess) against a local copy of
the sites, into the test database. Includes the simulated source change."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from conftest import BOOKS_SITE, QUOTES_SITE

pytestmark = [pytest.mark.db, pytest.mark.e2e]
SRC = Path(__file__).parent.parent / "src"


def crawl(spider: str, start_url: str, **env: str) -> subprocess.CompletedProcess[str]:
    environment = {
        **os.environ,
        "PYTHONPATH": str(SRC),
        "CRAWL_DELAY": "0",
        "CRAWL_LOG_LEVEL": "INFO",
        **env,
    }
    return subprocess.run(
        [sys.executable, "-m", "scraping_to_api", "crawl", spider, "--start-url", start_url],
        env=environment,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )


def last_run(db: Any) -> dict[str, Any]:
    cursor = db.execute("SELECT * FROM crawl_runs ORDER BY id DESC LIMIT 1")
    names = [c.name for c in cursor.description]
    return dict(zip(names, cursor.fetchone(), strict=True))


def test_books_crawl_stores_every_book_then_finds_them_unchanged(db: Any, serve: Any) -> None:
    site = serve(BOOKS_SITE)
    first = crawl("books", f"{site.url}/catalogue/page-1.html")
    assert first.returncode == 0, first.stderr[-3000:]
    run = last_run(db)
    assert run["status"] == "finished"
    assert (run["pages"], run["inserted"], run["items_invalid"], run["low_yield"]) == (
        42,
        40,
        0,
        False,
    )
    assert db.execute("SELECT count(*) FROM books").fetchone()[0] == 40

    second = crawl("books", f"{site.url}/catalogue/page-1.html")
    assert second.returncode == 0, second.stderr[-3000:]
    run = last_run(db)
    assert (run["inserted"], run["updated"], run["unchanged"]) == (0, 0, 40)
    assert run["baseline_rows"] == 40


def test_quotes_crawl_follows_authors(db: Any, serve: Any) -> None:
    site = serve(QUOTES_SITE)
    result = crawl("quotes", f"{site.url}/")
    assert result.returncode == 0, result.stderr[-3000:]
    authors = len(list((QUOTES_SITE / "author").glob("*/index.html")))
    run = last_run(db)
    assert run["inserted"] == 20 + authors
    assert db.execute("SELECT count(*) FROM quotes").fetchone()[0] == 20
    assert db.execute("SELECT count(*) FROM authors").fetchone()[0] == authors
    # Every quote's author page was stored.
    orphans = db.execute(
        "SELECT count(*) FROM quotes q LEFT JOIN authors a ON a.slug = q.author_slug WHERE a.slug IS NULL"
    ).fetchone()[0]
    assert orphans == 0


@pytest.mark.browser
def test_js_crawl_renders_pages_and_merges_with_static_quotes(db: Any, serve: Any) -> None:
    site = serve(QUOTES_SITE)
    static = crawl("quotes", f"{site.url}/")
    assert static.returncode == 0, static.stderr[-3000:]
    rendered = crawl("quotes_js", f"{site.url}/js/")
    assert rendered.returncode == 0, rendered.stderr[-3000:]
    run = last_run(db)
    assert run["spider"] == "quotes_js"
    assert (run["pages"], run["inserted"], run["unchanged"]) == (2, 0, 20)
    sources = db.execute("SELECT DISTINCT sources FROM quotes").fetchall()
    assert sources == [(["quotes", "quotes_js"],)]


def test_source_change_raises_low_yield_alert(
    db: Any, serve: Any, changed_books_site: Path, webhook: Any
) -> None:
    """Three normal runs build the baseline; then the listing markup changes."""
    normal = serve(BOOKS_SITE)
    for _ in range(3):
        assert crawl("books", f"{normal.url}/catalogue/page-1.html").returncode == 0

    changed = serve(changed_books_site)
    result = crawl("books", f"{changed.url}/catalogue/page-1.html", ALERT_WEBHOOK_URL=webhook.url)

    assert result.returncode == 2, result.stderr[-3000:]  # finished, but alert raised
    run = last_run(db)
    assert (run["status"], run["rows_stored"], run["low_yield"], run["alert_sent"]) == (
        "finished",
        0,
        True,
        True,
    )
    assert run["pages"] == 2  # the listing pages were fetched; no book links were found
    (alert,) = webhook.received
    assert alert["alert"] == "ScrapeLowYield"
    assert (alert["spider"], alert["rows_stored"], alert["baseline_rows"]) == ("books", 0, 40.0)
    assert "LOW YIELD ALERT" in result.stderr
    # The data from the healthy runs is still there.
    assert db.execute("SELECT count(*) FROM books").fetchone()[0] == 40


def test_overlapping_crawls_of_one_spider_are_refused(db: Any, serve: Any) -> None:
    site = serve(BOOKS_SITE)
    db.execute("SELECT pg_advisory_lock(hashtext('crawl:books'))")
    try:
        result = crawl("books", f"{site.url}/catalogue/page-1.html")
    finally:
        db.execute("SELECT pg_advisory_unlock(hashtext('crawl:books'))")
    assert result.returncode == 1
    assert "another books crawl is running" in result.stderr
    assert db.execute("SELECT count(*) FROM crawl_runs").fetchone()[0] == 0


def test_next_crawl_closes_the_run_of_a_killed_one(db: Any, serve: Any) -> None:
    site = serve(BOOKS_SITE)
    killed = db.execute("INSERT INTO crawl_runs (spider) VALUES ('books') RETURNING id").fetchone()
    result = crawl("books", f"{site.url}/catalogue/page-1.html")
    assert result.returncode == 0, result.stderr[-3000:]
    assert "closed 1 run(s) that never finished" in result.stderr
    row = db.execute("SELECT status, finish_reason FROM crawl_runs WHERE id = %s", killed)
    assert row.fetchone() == ("failed", "lost")


def test_crawl_fails_when_its_run_cannot_be_saved(db: Any, serve: Any) -> None:
    """Scrapy only logs an error in the closing handler; the exit code must still tell."""
    site = serve(BOOKS_SITE)
    db.execute("ALTER TABLE crawl_runs ADD CONSTRAINT refuse CHECK (status <> 'finished')")
    try:
        result = crawl("books", f"{site.url}/catalogue/page-1.html")
    finally:
        db.execute("ALTER TABLE crawl_runs DROP CONSTRAINT refuse")
    assert "Spider closed (finished)" in result.stderr
    assert result.returncode == 1


@pytest.mark.parametrize("options", [[], ["--spider", "books"]])
def test_scrapy_shell_leaves_no_run(db: Any, serve: Any, options: list[str]) -> None:
    url = f"{serve(BOOKS_SITE).url}/catalogue/page-1.html"
    result = subprocess.run(
        [sys.executable, "-m", "scrapy", "shell", *options, url, "-c", "response.status"],
        cwd=SRC.parent,
        env={**os.environ, "PYTHONPATH": str(SRC), "CRAWL_DELAY": "0"},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert "200" in result.stdout, result.stderr[-3000:]
    assert db.execute("SELECT count(*) FROM crawl_runs").fetchone()[0] == 0


def test_failing_pages_and_parser_errors_are_counted_once(
    db: Any, serve: Any, tmp_path: Path
) -> None:
    """One book page always answers 503; another has an image URL that makes the parser raise."""
    root = tmp_path / "books"
    shutil.copytree(BOOKS_SITE, root)
    down, malformed = sorted((root / "catalogue").glob("*_*/index.html"))[:2]
    html = malformed.read_text(encoding="utf-8")
    malformed.write_text(html.replace('src="../../media/', 'src="http://['), encoding="utf-8")
    site = serve(root, unavailable=f"/catalogue/{down.parent.name}/index.html")
    result = crawl("books", f"{site.url}/catalogue/page-1.html")
    assert result.returncode == 0, result.stderr[-3000:]
    run = last_run(db)
    assert run["http_errors"] == 1
    assert run["spider_errors"] == 1
    assert run["inserted"] == 38
