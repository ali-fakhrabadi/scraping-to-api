"""Export crawl results from the database to JSON (the numbers the README quotes).

    DEV_UID=$(id -u) docker compose --profile dev run --rm -e DB_NAME=scraping dev \
        python3 scripts/results.py docs/results/crawl-results.json
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from scraping_to_api import USER_AGENT
from scraping_to_api.crawl import settings
from scraping_to_api.db import connect

RUNS = """
SELECT id, spider, status, finish_reason, started_at, finished_at,
       round(EXTRACT(EPOCH FROM finished_at - started_at)::numeric, 1) AS duration_seconds,
       pages, round((pages * 60 / EXTRACT(EPOCH FROM finished_at - started_at))::numeric, 1)
           AS pages_per_minute,
       http_errors, spider_errors, items_scraped, items_invalid, duplicates, inserted, updated, unchanged,
       rows_stored, baseline_rows, low_yield, alert_sent
FROM crawl_runs WHERE status <> 'running' ORDER BY id
"""

CHECKS = {
    "books": "SELECT count(*) FROM books",
    "quotes": "SELECT count(*) FROM quotes",
    "authors": "SELECT count(*) FROM authors",
    "categories": "SELECT count(DISTINCT category) FROM books",
    "validation_errors": "SELECT count(*) FROM validation_errors",
    "quotes_seen_by_both_spiders": (
        "SELECT count(*) FROM quotes WHERE sources @> ARRAY['quotes', 'quotes_js']"
    ),
    "quotes_without_author_row": (
        "SELECT count(*) FROM quotes q LEFT JOIN authors a ON a.slug = q.author_slug"
        " WHERE a.slug IS NULL"
    ),
    "books_without_description": "SELECT count(*) FROM books WHERE description IS NULL",
    "books_out_of_stock": "SELECT count(*) FROM books WHERE availability = 0",
}


def plain(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def main(output: str) -> None:
    with connect(application_name="results") as conn:
        cursor = conn.execute(RUNS)
        names = [c.name for c in cursor.description or []]
        runs = [{n: plain(v) for n, v in zip(names, row, strict=True)} for row in cursor]
        checks = {}
        for name, sql in CHECKS.items():
            row = conn.execute(sql.encode()).fetchone()
            checks[name] = row[0] if row else None
    result = {
        "exported_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "crawl_settings": {
            "user_agent": USER_AGENT,
            "robots_txt_obeyed": settings.ROBOTSTXT_OBEY,
            "download_delay_seconds": settings.DOWNLOAD_DELAY,
            "concurrent_requests_per_domain": settings.CONCURRENT_REQUESTS_PER_DOMAIN,
            "autothrottle": settings.AUTOTHROTTLE_ENABLED,
        },
        "runs": runs,
        "data_checks": checks,
    }
    path = Path(output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps({"runs": len(runs), **checks}))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "docs/results/crawl-results.json")
