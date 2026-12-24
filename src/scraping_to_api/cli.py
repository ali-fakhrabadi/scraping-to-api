"""Command line: migrate, crawl, schedule, export the OpenAPI schema.

    python -m scraping_to_api migrate
    python -m scraping_to_api crawl books [--start-url URL]
    python -m scraping_to_api accept books
    python -m scraping_to_api schedule
    python -m scraping_to_api openapi docs/openapi.json

``crawl`` exits 0 when the run finished, 2 when it finished but raised the low-yield alert,
and 1 when it failed or its result could not be saved, so cron or CI can act on it.
A wrong command line exits 1 too (argparse would use 2), so 2 always means low yield.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path
from typing import NoReturn

SETTINGS_MODULE = "scraping_to_api.crawl.settings"


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(1, f"{self.prog}: error: {message}\n")


def cmd_migrate(_: argparse.Namespace) -> int:
    from scraping_to_api.db import connect, migrate

    with connect(application_name="migrate") as conn:
        applied = migrate(conn)
    print(f"applied {len(applied)} migration(s): {', '.join(applied) or 'none pending'}")
    return 0


def cmd_crawl(args: argparse.Namespace) -> int:
    from scraping_to_api.config import AlertSettings

    try:
        AlertSettings.from_env()  # used when the crawl ends: a typo must not cost a whole crawl
    except ValueError as exc:
        print(f"invalid alert settings: {exc}", file=sys.stderr)
        return 1
    os.environ.setdefault("SCRAPY_SETTINGS_MODULE", SETTINGS_MODULE)
    from scrapy.crawler import CrawlerProcess
    from scrapy.utils.project import get_project_settings

    process = CrawlerProcess(get_project_settings())
    crawler = process.create_crawler(args.spider)
    kwargs = {"start_url": args.start_url} if args.start_url else {}
    process.crawl(crawler, **kwargs)
    process.start()
    stats = crawler.stats.get_stats() if crawler.stats else {}
    # Scrapy only logs errors raised while a crawl closes. RunRecorder sets run/low_yield after
    # the run is saved, so without it the run was not recorded and the crawl did not succeed.
    if stats.get("finish_reason") != "finished" or "run/low_yield" not in stats:
        return 1
    return 2 if stats["run/low_yield"] else 0


def cmd_accept(args: argparse.Namespace) -> int:
    from scraping_to_api.db import connect
    from scraping_to_api.runs import accept_run

    with connect(application_name="accept") as conn:
        try:
            run_id, rows = accept_run(conn, args.spider)
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 1
    print(f"accepted run {run_id}: {rows} rows are now the usual size for {args.spider}")
    return 0


def cmd_schedule(_: argparse.Namespace) -> int:  # pragma: no cover - long-running
    from scraping_to_api.scheduler import main

    main()
    return 0


def cmd_openapi(args: argparse.Namespace) -> int:
    from scraping_to_api.api.app import create_app

    text = json.dumps(create_app().openapi(), indent=2, ensure_ascii=False) + "\n"
    Path(args.output).write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {args.output}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = Parser(prog="scraping_to_api", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("migrate", help="apply database migrations").set_defaults(func=cmd_migrate)
    crawl = sub.add_parser("crawl", help="run one crawl now")
    crawl.add_argument("spider", choices=["books", "quotes", "quotes_js"])
    crawl.add_argument("--start-url", help="crawl a copy of the site (tests, demos)")
    crawl.set_defaults(func=cmd_crawl)
    accept = sub.add_parser("accept", help="accept the last run's rows as the new usual size")
    accept.add_argument("spider", choices=["books", "quotes", "quotes_js"])
    accept.set_defaults(func=cmd_accept)
    sub.add_parser("schedule", help="run crawls on the cron schedule").set_defaults(
        func=cmd_schedule
    )
    openapi = sub.add_parser("openapi", help="write the API's OpenAPI schema")
    openapi.add_argument("output")
    openapi.set_defaults(func=cmd_openapi)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command != "crawl":  # Scrapy configures logging for crawls itself
        logging.basicConfig(
            level=os.environ.get("LOG_LEVEL", "INFO"),
            format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        )
    return int(args.func(args))


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
