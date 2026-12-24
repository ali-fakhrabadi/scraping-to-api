"""Cron-style scheduler. Each crawl runs in its own process (Twisted's reactor cannot be
restarted, and a crash in one crawl must not take the scheduler down)."""

from __future__ import annotations

import logging
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from scraping_to_api.config import env, env_int

log = logging.getLogger(__name__)

DEFAULT_SCHEDULE = "books=0 3 * * *; quotes=20 3 * * *; quotes_js=40 3 * * *"
SPIDERS = ("books", "quotes", "quotes_js")
EXIT_MEANING = {0: "finished", 1: "failed", 2: "low yield (alert raised)"}


@dataclass(frozen=True)
class Job:
    spider: str
    cron: str


def parse_schedule(text: str) -> list[Job]:
    """'books=0 3 * * *; quotes=20 3 * * *' -> jobs. Unknown spiders are an error."""
    jobs: list[Job] = []
    for part in text.split(";"):
        part = part.strip()
        if not part:
            continue
        spider, sep, cron = part.partition("=")
        spider, cron = spider.strip(), cron.strip()
        if not sep or not cron:
            raise ValueError(f"schedule entry must look like 'spider=<cron>': {part!r}")
        if spider not in SPIDERS:
            raise ValueError(f"unknown spider {spider!r}; known: {', '.join(SPIDERS)}")
        CronTrigger.from_crontab(cron, timezone="UTC")  # validates the expression
        jobs.append(Job(spider, cron))
    if not jobs:
        raise ValueError("schedule is empty")
    return jobs


def parse_run_on_start(text: str) -> list[str]:
    """'books, quotes' -> spiders to run once at start. Unknown spiders are an error."""
    spiders = [part.strip() for part in text.split(",") if part.strip()]
    for spider in spiders:
        if spider not in SPIDERS:
            raise ValueError(
                f"unknown spider {spider!r} in RUN_ON_START; known: {', '.join(SPIDERS)}"
            )
    return spiders


def run_crawl(spider: str, timeout: int) -> int:
    """Run one crawl in a child process and return its exit code (see EXIT_MEANING)."""
    started = time.monotonic()
    log.info("starting %s crawl", spider)
    try:
        code = subprocess.run(  # noqa: S603 - fixed argv, spider name is validated
            [sys.executable, "-m", "scraping_to_api", "crawl", spider],
            timeout=timeout,
            check=False,
        ).returncode
    except subprocess.TimeoutExpired:
        log.error("%s crawl timed out after %s s", spider, timeout)
        return 1
    log.info(
        "%s crawl ended in %.0f s: exit %s (%s)",
        spider,
        time.monotonic() - started,
        code,
        EXIT_MEANING.get(code, "unexpected"),
    )
    return code


def heartbeat(path: Path) -> None:
    path.write_text(str(int(time.time())), encoding="utf-8")


def run_crawls(spiders: list[str], timeout: int) -> None:
    """The RUN_ON_START crawls, one after the other."""
    for spider in spiders:
        run_crawl(spider, timeout)


def build_scheduler(
    jobs: list[Job], timeout: int, heartbeat_file: Path, run_first: list[str] | None = None
) -> BlockingScheduler:
    scheduler = BlockingScheduler(timezone="UTC")
    if run_first:
        # A job like the others, so the heartbeat and the schedule go on while it runs.
        scheduler.add_job(
            run_crawls, args=(run_first, timeout), id="run-on-start", misfire_grace_time=None
        )
    for job in jobs:
        scheduler.add_job(
            run_crawl,
            CronTrigger.from_crontab(job.cron, timezone="UTC"),
            args=(job.spider, timeout),
            id=f"crawl-{job.spider}",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
        )
    scheduler.add_job(
        heartbeat, IntervalTrigger(seconds=30), args=(heartbeat_file,), id="heartbeat"
    )
    return scheduler


def main() -> None:  # pragma: no cover - long-running process; parts are unit-tested
    jobs = parse_schedule(env("CRAWL_SCHEDULE", DEFAULT_SCHEDULE) or DEFAULT_SCHEDULE)
    run_first = parse_run_on_start(env("RUN_ON_START", "") or "")
    timeout = env_int("CRAWL_TIMEOUT", 3 * 3600)
    heartbeat_file = Path(env("HEARTBEAT_FILE", "/tmp/scheduler-heartbeat") or "")  # noqa: S108
    heartbeat(heartbeat_file)
    for job in jobs:
        log.info("scheduled %s at '%s' (UTC)", job.spider, job.cron)
    try:
        build_scheduler(jobs, timeout, heartbeat_file, run_first).start()
    except (KeyboardInterrupt, SystemExit):
        sys.exit(0)
