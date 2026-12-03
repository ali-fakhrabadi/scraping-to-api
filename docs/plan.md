# Implementation plan

Goal: collect public data on a schedule, store it clean in PostgreSQL, serve it through a
read API, and notice at once when a source changes. The sources are the two sites built for
scraping practice: `books.toscrape.com` and `quotes.toscrape.com`, including its JavaScript
variant (`/js/`). No other site is crawled.

## Phases (one commit each)

1. **Foundation.** Project layout, hash-locked dependencies, Dockerfile (API, crawler and dev
   targets), Compose stack with least-privilege database roles, forward-only SQL migrations,
   and saved HTML fixtures (`scripts/fetch_fixtures.py`, fetched once, politely).
2. **Crawling and storage.** Scrapy spiders (books; quotes + author pages; quotes rendered in
   Chromium through scrapy-playwright), pydantic models that turn raw strings into typed rows,
   pipelines for validation (failures stored with reasons), de-duplication within a run and
   upserts with change detection (inserted / updated / unchanged). Every crawl is recorded in
   `crawl_runs`; an advisory lock stops two crawls of one spider overlapping. A cron-style
   scheduler runs each crawl in its own process.
3. **API and monitoring.** FastAPI read API (filters, sorting, pagination, OpenAPI schema
   committed and checked by a test), Prometheus metrics (request latency, crawl health from the
   run history), the low-yield check (a run storing less than half the median of recent healthy
   runs raises an alert, logged and sent to an optional webhook), Prometheus alert rules with
   `promtool` unit tests.
4. **CI.** Lint, format, types, the full test suite with coverage against PostgreSQL and
   Chromium, alert-rule tests, image builds, a Compose smoke test, dependency audit, secret scan.
5. **Measured results.** Full crawls of the real sites at the polite rate, the validation
   failure rate, tests and coverage, API latency with k6, then README, screenshots and an
   evidence image.

## Politeness rules

- robots.txt obeyed (`ROBOTSTXT_OBEY`), one request at a time per site, at least 1 s apart,
  AutoThrottle on top, retries with backoff for 429/5xx.
- An honest User-Agent that names the project and links to this repository; no personal data.
- The JavaScript spider skips images, stylesheets, fonts and media in the browser.
- Daily schedule by default; tests and demos crawl a local copy of the saved pages.

## Testing

- Parsing tests on the saved pages (no network).
- Integration tests on a real PostgreSQL (upserts, pipelines, baselines, API).
- End-to-end tests run `python -m scraping_to_api crawl ...` in subprocesses against a local
  HTTP copy of the sites, including the JavaScript pages in Chromium and a "redesigned" copy of
  the books site that simulates a source change and must raise the low-yield alert.
