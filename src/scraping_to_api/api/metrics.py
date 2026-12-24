"""Prometheus metrics: API request latency plus crawl health read from the run history.

Crawl gauges are built from the database on every scrape, so they survive restarts of the
API and the scheduler, and a spider that stops running simply keeps an ageing timestamp
(the ``ScrapeStale`` alert watches that).

The API runs several uvicorn workers. With ``PROMETHEUS_MULTIPROC_DIR`` set (the API image sets
it), each worker keeps its latency histogram in files there and every scrape adds them up;
otherwise a scrape would see only the worker that happened to answer it.
"""

from __future__ import annotations

import math
import os
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from prometheus_client import REGISTRY, CollectorRegistry, Histogram, generate_latest
from prometheus_client import multiprocess as prometheus_multiprocess
from prometheus_client.core import GaugeMetricFamily, Metric
from prometheus_client.registry import Collector

MULTIPROC_DIR = os.environ.get("PROMETHEUS_MULTIPROC_DIR")
if MULTIPROC_DIR:
    Path(MULTIPROC_DIR).mkdir(parents=True, exist_ok=True)  # before the first metric opens a file

REQUEST_LATENCY = Histogram(
    "api_request_duration_seconds",
    "Time to answer an API request.",
    ["method", "route", "status"],
    buckets=(0.002, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
)

GAUGES: tuple[tuple[str, str, str], ...] = (
    ("scrape_last_run_timestamp_seconds", "When the spider's last run ended (Unix time).", "finished_ts"),
    ("scrape_last_run_success", "1 if the spider's last run finished normally.", "success"),
    ("scrape_last_run_rows", "Rows stored by the spider's last run.", "rows_stored"),
    ("scrape_last_run_baseline_rows", "Usual rows of the spider (highest median of its recent healthy runs).", "baseline_rows"),
    ("scrape_last_run_low_yield", "1 if the last run stored far fewer rows than usual and was not accepted.", "low_yield"),
    ("scrape_last_run_pages", "Pages fetched by the spider's last run.", "pages"),
    ("scrape_last_run_duration_seconds", "Duration of the spider's last run.", "duration_seconds"),
    ("scrape_last_run_invalid_items", "Items rejected by validation in the last run.", "items_invalid"),
    ("scrape_last_run_spider_errors", "Pages whose parsing raised an exception in the last run.", "spider_errors"),
)  # fmt: skip


class SnapshotCollector(Collector):
    def __init__(self, runs: Iterable[dict[str, Any]], tables: Iterable[dict[str, Any]]) -> None:
        self.runs = list(runs)
        self.tables = list(tables)

    def collect(self) -> Iterator[Metric]:
        for name, help_text, column in GAUGES:
            family = GaugeMetricFamily(name, help_text, labels=["spider"])
            for run in self.runs:
                if column == "success":
                    value: Any = run["status"] == "finished"
                else:
                    value = run[column]
                family.add_metric([run["spider"]], math.nan if value is None else float(value))
            yield family
        rows = GaugeMetricFamily("scrape_table_rows", "Rows per table.", labels=["table"])
        for table in self.tables:
            rows.add_metric([table["name"]], float(table["n"]))
        yield rows


def process_registry() -> CollectorRegistry:
    """This process's metrics, or the sum over all API workers in multiprocess mode."""
    if not MULTIPROC_DIR:
        return REGISTRY
    registry = CollectorRegistry()
    prometheus_multiprocess.MultiProcessCollector(registry, path=MULTIPROC_DIR)  # type: ignore[no-untyped-call]
    return registry


def render(runs: Iterable[dict[str, Any]], tables: Iterable[dict[str, Any]]) -> bytes:
    snapshot = CollectorRegistry(auto_describe=False)
    snapshot.register(SnapshotCollector(runs, tables))
    return generate_latest(process_registry()) + generate_latest(snapshot)
