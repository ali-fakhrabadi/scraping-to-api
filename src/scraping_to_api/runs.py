"""Crawl run history and the low-yield check.

A run is "low yield" when it stores fewer than ``LOW_YIELD_RATIO`` x the spider's usual rows.
That is what a changed page layout usually looks like: the crawl still "succeeds", but the
selectors match little or nothing.

"Usual" is the median of ``BASELINE_RUNS`` healthy runs in a row, and the highest such median
within the last ``TREND_RUNS`` healthy runs counts. So a source that loses a few rows in every run
is noticed too, instead of pulling its own baseline down. When a source really has become smaller,
``accept_run`` makes the new size the usual one.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

import psycopg

from scraping_to_api.alerts import send_webhook
from scraping_to_api.config import AlertSettings

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RunCounters:
    pages: int = 0
    http_errors: int = 0
    spider_errors: int = 0
    items_scraped: int = 0
    items_invalid: int = 0
    duplicates: int = 0
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0

    @classmethod
    def from_stats(cls, stats: dict[str, Any], retry_codes: Iterable[int] = ()) -> RunCounters:
        def get(key: str) -> int:
            return int(stats.get(key, 0) or 0)

        # A page that still answers 503 after the last retry is counted by both Scrapy
        # middlewares; what is left of max_reached are requests that never got an answer.
        ignored = "httperror/response_ignored"
        answered = sum(get(f"{ignored}_status_count/{code}") for code in retry_codes)
        unanswered = max(get("retry/max_reached") - answered, 0)
        return cls(
            # Pages the spider parsed: every response except robots.txt.
            pages=max(get("response_received_count") - get("robotstxt/response_count"), 0),
            http_errors=get(f"{ignored}_count") + unanswered,
            spider_errors=get("spider_exceptions/count"),
            items_scraped=get("item_scraped_count") + get("item_dropped_count"),
            items_invalid=get("pipeline/invalid"),
            duplicates=get("pipeline/duplicates"),
            inserted=get("db/inserted"),
            updated=get("db/updated"),
            unchanged=get("db/unchanged"),
        )

    @property
    def rows_stored(self) -> int:
        return self.inserted + self.updated + self.unchanged


@dataclass(frozen=True)
class RunResult:
    id: int
    spider: str
    status: str
    finish_reason: str
    started_at: datetime
    finished_at: datetime
    counters: RunCounters
    baseline_rows: float | None
    low_yield: bool

    @property
    def duration_seconds(self) -> float:
        return (self.finished_at - self.started_at).total_seconds()

    @property
    def pages_per_minute(self) -> float:
        seconds = self.duration_seconds
        return self.counters.pages * 60 / seconds if seconds > 0 else 0.0

    def alert_payload(self, settings: AlertSettings) -> dict[str, Any]:
        return {
            "alert": "ScrapeLowYield",
            "severity": "warning",
            "spider": self.spider,
            "run_id": self.id,
            "rows_stored": self.counters.rows_stored,
            "baseline_rows": self.baseline_rows,
            "threshold_ratio": settings.low_yield_ratio,
            "pages": self.counters.pages,
            "items_invalid": self.counters.items_invalid,
            "spider_errors": self.counters.spider_errors,
            "finish_reason": self.finish_reason,
            "started_at": self.started_at.isoformat(),
            "finished_at": self.finished_at.isoformat(),
            "summary": (
                f"{self.spider}: run {self.id} stored {self.counters.rows_stored} rows, "
                f"usual is {self.baseline_rows:g}. The source layout may have changed."
                if self.baseline_rows is not None
                else f"{self.spider}: run {self.id} stored no rows"
            ),
        }


def start_run(conn: psycopg.Connection[Any], spider: str) -> int:
    row = conn.execute(
        "INSERT INTO crawl_runs (spider) VALUES (%s) RETURNING id", (spider,)
    ).fetchone()
    if row is None:  # pragma: no cover - INSERT ... RETURNING always returns the row
        raise RuntimeError("could not create the run")
    return int(row[0])


def close_lost_runs(conn: psycopg.Connection[Any], spider: str) -> list[int]:
    """Mark runs left ``running`` by a killed process as failed. Returns their ids.

    Call it only while holding the spider's advisory lock: then no other crawl of this spider
    is alive, so every open run is a dead one. ``finished_at`` stays empty, because nobody saw
    the run end.
    """
    rows = conn.execute(
        "UPDATE crawl_runs SET status = 'failed', finish_reason = 'lost'"
        " WHERE spider = %s AND status = 'running' RETURNING id",
        (spider,),
    ).fetchall()
    return sorted(int(row[0]) for row in rows)


def baseline(
    conn: psycopg.Connection[Any], spider: str, before_id: int, runs: int, trend_runs: int
) -> float | None:
    """The spider's usual rows: the highest median of ``runs`` healthy runs in a row.

    Looks at the last ``trend_runs`` finished, healthy runs before this one, newest first in
    blocks of ``runs``; the newest block counts even when it is not full. Runs before the last
    accepted run are ignored.
    """
    row = conn.execute(
        "WITH healthy AS ("
        " SELECT rows_stored, (row_number() OVER (ORDER BY id DESC) - 1) / %(runs)s AS block"
        " FROM crawl_runs WHERE spider = %(spider)s AND id < %(before)s"
        " AND status = 'finished' AND (accepted OR NOT low_yield)"
        " AND id >= coalesce((SELECT max(id) FROM crawl_runs"
        "  WHERE spider = %(spider)s AND id < %(before)s AND accepted), 0)"
        " ORDER BY id DESC LIMIT %(trend)s),"
        " medians AS ("
        " SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY rows_stored) AS usual"
        " FROM healthy GROUP BY block HAVING block = 0 OR count(*) = %(runs)s)"
        " SELECT max(usual) FROM medians",
        {"spider": spider, "before": before_id, "runs": runs, "trend": trend_runs},
    ).fetchone()
    value = row[0] if row else None
    return float(value) if isinstance(value, int | float | Decimal) else None


def accept_run(conn: psycopg.Connection[Any], spider: str) -> tuple[int, int]:
    """Make the spider's last finished run the new usual size. Returns its id and rows.

    For a source that has really become smaller: later runs are compared with this one and its
    successors, so the alert ends. The run keeps its ``low_yield`` flag in the history.
    """
    row = conn.execute(
        "SELECT id, rows_stored FROM crawl_runs WHERE spider = %s AND status = 'finished'"
        " ORDER BY id DESC LIMIT 1",
        (spider,),
    ).fetchone()
    if row is None:
        raise ValueError(f"{spider} has no finished run")
    run_id, rows = int(row[0]), int(row[1])
    if rows == 0:
        # Every later run would pass against a baseline of zero rows.
        raise ValueError(f"run {run_id} of {spider} stored no rows; it cannot be the usual size")
    conn.execute("UPDATE crawl_runs SET accepted = true WHERE id = %s", (run_id,))
    return run_id, rows


def is_low_yield(rows: int, baseline_rows: float | None, ratio: float) -> bool:
    if baseline_rows is None:
        # No history yet: only an empty run is suspicious.
        return rows == 0
    return rows < baseline_rows * ratio


def finish_run(
    conn: psycopg.Connection[Any],
    run_id: int,
    spider: str,
    counters: RunCounters,
    finish_reason: str,
    settings: AlertSettings,
) -> RunResult:
    status = "finished" if finish_reason == "finished" else "failed"
    usual = baseline(conn, spider, run_id, settings.baseline_runs, settings.trend_runs)
    low = is_low_yield(counters.rows_stored, usual, settings.low_yield_ratio)
    row = conn.execute(
        "UPDATE crawl_runs SET finished_at = clock_timestamp(), status = %(status)s,"
        " finish_reason = %(reason)s, pages = %(pages)s, http_errors = %(http_errors)s,"
        " spider_errors = %(spider_errors)s,"
        " items_scraped = %(items_scraped)s, items_invalid = %(items_invalid)s,"
        " duplicates = %(duplicates)s, inserted = %(inserted)s, updated = %(updated)s,"
        " unchanged = %(unchanged)s, baseline_rows = %(baseline)s, low_yield = %(low)s"
        " WHERE id = %(id)s RETURNING started_at, finished_at",
        {
            **asdict(counters),
            "status": status,
            "reason": finish_reason,
            "baseline": usual,
            "low": low,
            "id": run_id,
        },
    ).fetchone()
    if row is None:
        raise LookupError(f"run {run_id} does not exist")
    return RunResult(
        id=run_id,
        spider=spider,
        status=status,
        finish_reason=finish_reason,
        started_at=row[0],
        finished_at=row[1],
        counters=counters,
        baseline_rows=usual,
        low_yield=low,
    )


def raise_alert(conn: psycopg.Connection[Any], result: RunResult, settings: AlertSettings) -> bool:
    """Log the low-yield alert and send it to the webhook if one is configured."""
    payload = result.alert_payload(settings)
    log.error("LOW YIELD ALERT %s", payload["summary"])
    if not settings.webhook_url:
        return False
    sent = send_webhook(settings.webhook_url, payload, settings.webhook_timeout)
    if sent:
        conn.execute("UPDATE crawl_runs SET alert_sent = true WHERE id = %s", (result.id,))
    return sent
