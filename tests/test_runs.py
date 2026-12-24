"""Run history, baselines and the low-yield alert."""

from __future__ import annotations

from typing import Any

import pytest

from scraping_to_api.alerts import send_webhook
from scraping_to_api.config import AlertSettings
from scraping_to_api.runs import (
    RunCounters,
    accept_run,
    baseline,
    close_lost_runs,
    finish_run,
    is_low_yield,
    raise_alert,
    start_run,
)


def settings(webhook_url: str | None = None) -> AlertSettings:
    return AlertSettings(
        low_yield_ratio=0.5,
        baseline_runs=5,
        trend_runs=30,
        webhook_url=webhook_url,
        webhook_timeout=5,
    )


def test_counters_from_scrapy_stats() -> None:
    counters = RunCounters.from_stats(
        {
            "response_received_count": 1052,
            "robotstxt/response_count": 1,
            "httperror/response_ignored_count": 2,
            "retry/max_reached": 1,
            "item_scraped_count": 990,
            "item_dropped_count": 10,
            "pipeline/invalid": 7,
            "pipeline/duplicates": 3,
            "db/inserted": 900,
            "db/updated": 40,
            "db/unchanged": 50,
            "spider_exceptions/count": 4,
            "spider_exceptions/KeyError": 4,
        }
    )
    assert counters.pages == 1051
    assert counters.http_errors == 3
    assert counters.spider_errors == 4
    assert counters.items_scraped == 1000
    assert counters.rows_stored == 990


def test_page_failing_after_every_retry_is_one_http_error() -> None:
    stats = {
        "httperror/response_ignored_count": 3,  # one 404 and two pages that stayed 503
        "httperror/response_ignored_status_count/404": 1,
        "httperror/response_ignored_status_count/503": 2,
        "retry/max_reached": 3,  # the two 503 pages and one timeout
    }
    assert RunCounters.from_stats(stats, [500, 502, 503]).http_errors == 4


@pytest.mark.parametrize(
    ("rows", "usual", "low"),
    [
        (0, None, True),
        (5, None, False),
        (499, 1000.0, True),
        (500, 1000.0, False),
        (1000, 1000.0, False),
    ],
)
def test_is_low_yield(rows: int, usual: float | None, low: bool) -> None:
    assert is_low_yield(rows, usual, 0.5) is low


def finish(
    db: Any, spider: str, rows: int, reason: str = "finished", hook: str | None = None
) -> Any:
    run = start_run(db, spider)
    return finish_run(
        db, run, spider, RunCounters(pages=rows // 20, inserted=rows), reason, settings(hook)
    )


@pytest.mark.db
def test_baseline_is_median_of_recent_healthy_runs(db: Any) -> None:
    for rows in (1000, 980, 1000, 1010, 30):  # the last one is low yield
        finish(db, "books", rows)
    finish(db, "quotes", 5)  # other spiders don't count
    finish(db, "books", 900, reason="shutdown")  # failed runs don't count
    run = start_run(db, "books")
    assert baseline(db, "books", run, 5, 30) == 1000.0
    assert baseline(db, "books", run, 2, 30) == pytest.approx(1005.0)


@pytest.mark.db
def test_first_run_has_no_baseline(db: Any) -> None:
    result = finish(db, "books", 1000)
    assert result.baseline_rows is None
    assert result.low_yield is False
    assert result.status == "finished"
    assert result.duration_seconds >= 0


@pytest.mark.db
def test_sudden_drop_is_flagged_and_alert_delivered(db: Any, webhook: Any) -> None:
    for _ in range(3):
        finish(db, "books", 1000)
    result = finish(db, "books", 12, hook=webhook.url)
    assert result.low_yield is True
    assert result.baseline_rows == 1000.0
    assert raise_alert(db, result, settings(webhook.url)) is True
    (payload,) = webhook.received
    assert payload["alert"] == "ScrapeLowYield"
    assert payload["spider"] == "books"
    assert payload["rows_stored"] == 12
    assert payload["baseline_rows"] == 1000.0
    assert "layout may have changed" in payload["summary"]
    row = db.execute(
        "SELECT low_yield, alert_sent FROM crawl_runs WHERE id = %s", (result.id,)
    ).fetchone()
    assert row == (True, True)


@pytest.mark.db
def test_alert_without_webhook_is_only_logged(db: Any, caplog: pytest.LogCaptureFixture) -> None:
    result = finish(db, "quotes", 0)
    assert result.low_yield is True
    assert raise_alert(db, result, settings()) is False
    assert "LOW YIELD ALERT quotes: run" in caplog.text
    assert "stored no rows" in caplog.text


@pytest.mark.db
def test_failed_run_status(db: Any) -> None:
    result = finish(db, "books", 400, reason="shutdown")
    assert result.status == "failed"


def test_webhook_failures_do_not_raise(caplog: pytest.LogCaptureFixture) -> None:
    assert send_webhook("ftp://example.invalid/", {}) is False
    assert send_webhook("http://127.0.0.1:9/unreachable", {"a": 1}, timeout=2) is False
    assert "alert webhook failed" in caplog.text


@pytest.mark.db
def test_lost_runs_are_closed_as_failed(db: Any) -> None:
    killed = start_run(db, "books")
    other_spider = start_run(db, "quotes")
    healthy = finish(db, "books", 1000).id
    assert close_lost_runs(db, "books") == [killed]
    assert close_lost_runs(db, "books") == []
    rows = db.execute(
        "SELECT id, status, finish_reason, finished_at IS NULL FROM crawl_runs ORDER BY id"
    ).fetchall()
    assert rows == [
        (killed, "failed", "lost", True),
        (other_spider, "running", None, True),
        (healthy, "finished", "finished", False),
    ]


@pytest.mark.db
def test_slow_decline_is_flagged(db: Any) -> None:
    """5 % fewer rows in every run: never far below the last 5 runs, but far below the usual."""
    rows, results = 1000.0, []
    for _ in range(25):
        results.append(finish(db, "books", int(rows)))
        rows *= 0.95
    flagged = [r for r in results if r.low_yield]
    assert flagged, "the decline was never noticed"
    assert flagged[0].counters.rows_stored < 500 <= flagged[0].baseline_rows
    # Once flagged, it stays flagged: the shrunken runs do not become the usual.
    assert all(r.low_yield for r in results[results.index(flagged[0]) :])


@pytest.mark.db
def test_one_unusually_big_run_does_not_raise_the_baseline(db: Any) -> None:
    for rows in (1000, 1000, 1000, 1000, 5000, 1000):
        finish(db, "books", rows)
    assert finish(db, "books", 1000).low_yield is False


@pytest.mark.db
def test_accepted_run_becomes_the_usual_size(db: Any) -> None:
    for _ in range(6):
        finish(db, "books", 1000)
    assert finish(db, "books", 300).low_yield is True
    shrunk = finish(db, "books", 300)
    assert shrunk.low_yield is True
    assert accept_run(db, "books") == (shrunk.id, 300)
    after = finish(db, "books", 290)
    assert (after.baseline_rows, after.low_yield) == (300.0, False)
    assert finish(db, "books", 100).low_yield is True  # the check still works at the new size


@pytest.mark.db
def test_accept_refuses_an_empty_or_missing_run(db: Any) -> None:
    with pytest.raises(ValueError, match="no finished run"):
        accept_run(db, "books")
    finish(db, "books", 0)
    with pytest.raises(ValueError, match="stored no rows"):
        accept_run(db, "books")
