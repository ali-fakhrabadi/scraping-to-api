"""Item pipelines: validate -> de-duplicate within the run -> upsert into PostgreSQL.

Methods take no ``spider`` argument (Scrapy 2.20+); the spider comes from the crawler."""

from __future__ import annotations

import json
import logging
from typing import Any

import psycopg
from pydantic import ValidationError
from scrapy.crawler import Crawler
from scrapy.exceptions import DropItem

from scraping_to_api.db import connect
from scraping_to_api.models import MODELS, Record, natural_key
from scraping_to_api.store import save_validation_error, upsert

log = logging.getLogger(__name__)


class _Pipeline:
    def __init__(self, crawler: Crawler) -> None:
        self.crawler = crawler
        if crawler.stats is None:  # pragma: no cover - Scrapy always provides stats
            raise RuntimeError("crawler has no stats collector")
        self.stats = crawler.stats

    @classmethod
    def from_crawler(cls, crawler: Crawler) -> _Pipeline:
        return cls(crawler)

    @property
    def spider_name(self) -> str:
        spider = self.crawler.spider
        return spider.name if spider is not None else "unknown"

    @property
    def run_id(self) -> int | None:
        value = self.stats.get_value("run/id")
        return int(value) if value is not None else None


class _DatabasePipeline(_Pipeline):
    conn: psycopg.Connection[Any] | None = None

    def open_spider(self) -> None:
        self.conn = connect(application_name=f"crawl:{self.spider_name}:{type(self).__name__}")

    def close_spider(self) -> None:
        if self.conn is not None:
            self.conn.close()
            self.conn = None

    @property
    def db(self) -> psycopg.Connection[Any]:
        if self.conn is None:  # pragma: no cover - Scrapy opens pipelines first
            raise RuntimeError("pipeline used before open_spider")
        return self.conn


class ValidationPipeline(_DatabasePipeline):
    """Raw dict -> pydantic record. Failures are stored with their reasons and dropped."""

    def process_item(self, item: Any) -> dict[str, Any]:
        raw = dict(item)
        kind = str(raw.pop("kind", ""))
        model = MODELS.get(kind)
        self.stats.inc_value(f"pipeline/seen/{kind or 'unknown'}")
        try:
            if model is None:
                raise ValueError(f"unknown item kind {kind!r}")
            record = model.model_validate(raw)
        except (ValidationError, ValueError) as exc:
            errors = (
                json.loads(exc.json(include_url=False))
                if isinstance(exc, ValidationError)
                else [{"type": "unknown_kind", "msg": str(exc)}]
            )
            save_validation_error(
                self.db,
                run_id=self.run_id,
                spider=self.spider_name,
                kind=kind or "unknown",
                url=raw.get("url"),
                errors=errors,
                raw=raw,
            )
            self.stats.inc_value("pipeline/invalid")
            self.stats.inc_value(f"pipeline/invalid/{kind or 'unknown'}")
            fields = ", ".join(".".join(map(str, e.get("loc", ()))) or e["type"] for e in errors)
            raise DropItem(f"invalid {kind or 'item'} at {raw.get('url')}: {fields}") from None
        return {"record": record}


class DeduplicationPipeline(_Pipeline):
    """Drops a second copy of the same record (same natural key) within one run."""

    def open_spider(self) -> None:
        self.seen: set[tuple[str, str]] = set()

    def process_item(self, item: dict[str, Any]) -> dict[str, Any]:
        key = natural_key(item["record"])
        if key in self.seen:
            self.stats.inc_value("pipeline/duplicates")
            raise DropItem(f"duplicate {key[0]} {key[1]}")
        self.seen.add(key)
        return item


class PostgresPipeline(_DatabasePipeline):
    """Upserts each record and counts inserted / updated / unchanged rows."""

    def process_item(self, item: dict[str, Any]) -> dict[str, Any]:
        record: Record = item["record"]
        outcome = upsert(self.db, record, self.run_id)
        self.stats.inc_value(f"db/{outcome}")
        self.stats.inc_value(f"db/{outcome}/{record.kind}")
        return item
