"""Scrapy extension that records each crawl in ``crawl_runs`` and raises the low-yield alert.

It also takes a PostgreSQL advisory lock per spider, so a scheduled run and a manual run of
the same spider never overlap (the second one closes at once with reason ``already_running``).
Runs left open by a killed process are closed as ``lost`` by the next crawl of that spider.
"""

from __future__ import annotations

import logging
from typing import Any

import psycopg
from scrapy import Spider, signals
from scrapy.crawler import Crawler
from scrapy.exceptions import NotConfigured
from scrapy.statscollectors import StatsCollector

from scraping_to_api.config import AlertSettings
from scraping_to_api.db import connect
from scraping_to_api.runs import RunCounters, close_lost_runs, finish_run, raise_alert, start_run
from scraping_to_api.spiders import SandboxSpider

log = logging.getLogger(__name__)


class RunRecorder:
    def __init__(self, crawler: Crawler) -> None:
        self.crawler = crawler
        self.conn: psycopg.Connection[Any] | None = None
        self.run_id: int | None = None
        self.lock_key = ""
        crawler.signals.connect(self.spider_opened, signal=signals.spider_opened)
        crawler.signals.connect(self.spider_closed, signal=signals.spider_closed)

    @property
    def stats(self) -> StatsCollector:
        if self.crawler.stats is None:  # pragma: no cover - Scrapy always provides stats
            raise RuntimeError("crawler has no stats collector")
        return self.crawler.stats

    @classmethod
    def from_crawler(cls, crawler: Crawler) -> RunRecorder:
        # `scrapy shell` opens a spider without calling crawl() and never closes it, so it would
        # leave a run open for good. `scrapy fetch` crawls with Scrapy's own default spider.
        if not crawler.crawling or not issubclass(crawler.spidercls, SandboxSpider):
            raise NotConfigured("not a crawl of one of this project's spiders")
        return cls(crawler)

    def spider_opened(self, spider: Spider) -> None:
        self.conn = connect(application_name=f"crawl:{spider.name}:runs")
        self.lock_key = f"crawl:{spider.name}"
        row = self.conn.execute(
            "SELECT pg_try_advisory_lock(hashtext(%s))", (self.lock_key,)
        ).fetchone()
        if not (row and row[0]):
            log.warning("another %s crawl is running; closing this one", spider.name)
            if self.crawler.engine is not None:
                self.crawler.engine.close_spider(spider, "already_running")
            return
        lost = close_lost_runs(self.conn, spider.name)
        if lost:
            log.warning("closed %s run(s) that never finished: %s", len(lost), lost)
        self.run_id = start_run(self.conn, spider.name)
        self.stats.set_value("run/id", self.run_id)
        log.info("crawl run %s started", self.run_id)

    def spider_closed(self, spider: Spider, reason: str) -> None:
        conn = self.conn
        if conn is None:  # pragma: no cover - spider_opened always runs first
            return
        try:
            if self.run_id is None:
                return
            counters = RunCounters.from_stats(
                self.stats.get_stats(),
                map(int, self.crawler.settings.getlist("RETRY_HTTP_CODES")),
            )
            settings = AlertSettings.from_env()
            result = finish_run(conn, self.run_id, spider.name, counters, reason, settings)
            self.stats.set_value("run/low_yield", result.low_yield)
            self.stats.set_value("run/pages_per_minute", round(result.pages_per_minute, 2))
            log.info(
                "crawl run %s %s: %s pages in %.1f s (%.1f pages/min), %s rows stored"
                " (%s new, %s updated, %s unchanged), %s invalid, %s duplicates, %s HTTP errors, %s spider errors",
                result.id,
                result.status,
                counters.pages,
                result.duration_seconds,
                result.pages_per_minute,
                counters.rows_stored,
                counters.inserted,
                counters.updated,
                counters.unchanged,
                counters.items_invalid,
                counters.duplicates,
                counters.http_errors,
                counters.spider_errors,
            )
            if result.low_yield:
                raise_alert(conn, result, settings)
        finally:
            conn.execute("SELECT pg_advisory_unlock_all()")
            conn.close()
            self.conn = None
