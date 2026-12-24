# Scraping-to-API

[![CI](https://github.com/ali-fakhrabadi/scraping-to-api/actions/workflows/ci.yml/badge.svg)](https://github.com/ali-fakhrabadi/scraping-to-api/actions/workflows/ci.yml)

A scheduled web-scraping pipeline that collects public data politely, validates and
de-duplicates it into PostgreSQL, serves it through a read API, and tells you as soon as a
source changes its layout.

- **Crawling:** Scrapy spiders, plus Playwright (Chromium) for pages that only exist after
  JavaScript runs. robots.txt obeyed, one request at a time per site, at least 1 s apart,
  AutoThrottle, retries with backoff, an honest User-Agent.
- **Clean data:** pydantic models turn raw strings into typed rows; rejected items are stored
  with their reasons; duplicates within a run are dropped; upserts report every row as
  inserted, updated or unchanged.
- **Read API:** FastAPI with filters, sorting, pagination and an OpenAPI schema, connected as a
  database role that can only `SELECT`.
- **Operations:** a cron-style scheduler, a run history, Prometheus metrics, and an alert when a
  run stores far fewer rows than usual.

The sources are the two sites built for scraping practice: [books.toscrape.com](https://books.toscrape.com)
and [quotes.toscrape.com](https://quotes.toscrape.com), including its JavaScript variant.

![Swagger UI of the read API](docs/images/swagger-ui.png)

## Results

Measured on 2026-12-03 on a lab VM (10 vCPU). Details and raw files: [docs/results](docs/results/README.md).

![Measured results: live crawls, source-change drill and API latency](docs/images/results-overview.png)

| | |
|---|---|
| Pages per minute at the polite rate | **59.5** (1,050-page books crawl in 17 min 38 s; the 1 s delay caps it at 60) |
| Rows collected | **1,000** books in 50 categories, **100** quotes, **50** authors |
| Validation failure rate | **0 of 2,500** scraped items in 6 live runs, 0 HTTP errors |
| Second crawl | 1,000 of 1,000 books unchanged: no rewrites |
| Source change | layout change -> 0 rows -> `ScrapeLowYield` firing in Prometheus **16 s** after the crawl |
| API latency (k6) | p95 **16.8 ms** at 50 req/s, **18.0 ms** at 200 req/s, 0 errors |
| Tests | **128** tests, **97.4 %** coverage (unit, PostgreSQL, real crawls of saved pages in Chromium) |

The first live crawl also found a real bug: the JavaScript pages have no author link, and my
slug rule turned `Madeleine L'Engle` into `Madeleine-L-Engle` while the site uses
`Madeleine-LEngle`. Fixed with a test; the story is in [docs/results](docs/results/README.md#a-real-data-quality-bug-the-first-crawl-found).

## How it works

```
 scheduler (cron, UTC) ──> python -m scraping_to_api crawl <spider>   (one process per crawl)
                              │
   books.toscrape.com  ──>  Scrapy ─┬─ ValidationPipeline ── pydantic model, rejects -> validation_errors
   quotes.toscrape.com ──>  Scrapy  ├─ DeduplicationPipeline ── same natural key twice in a run -> dropped
   quotes.../js/ ──> Chromium ──>   └─ PostgresPipeline ── upsert: inserted / updated / unchanged
                              │
                   RunRecorder: crawl_runs row, advisory lock, baseline + low-yield check -> log / webhook
                              │
                         PostgreSQL ──> FastAPI (read-only role) ──> /v1/... , /metrics ──> Prometheus rules
```

| Spider | Source | Yields |
|---|---|---|
| `books` | catalogue pages -> every book page | UPC, title, category, prices and tax, stock, rating, reviews, description, image |
| `quotes` | quote pages + each author page | quote text, author, tags; author birth date, place, bio |
| `quotes_js` | `/js/` pages rendered in Chromium | the same quotes; stored once with both sources recorded |

**Low-yield alert.** After each crawl the run's stored rows are compared with the spider's usual
rows. Below 50 % (configurable), the run is flagged, the crawl exits with code 2, an error is
logged, an optional JSON webhook is called, and the `scrape_last_run_low_yield` metric drives
the `ScrapeLowYield` Prometheus alert. A layout change usually looks exactly like this: no
errors, just almost no data.

"Usual" is the median of 5 healthy runs in a row, and the highest such median within the last 30
healthy runs counts, so a source that loses a little in every run is noticed too. The alert stays
on until the rows come back. If the source really has become smaller, accept its new size:

```sh
docker compose exec scheduler python3 -m scraping_to_api accept books
```

Each run also counts pages that could not be fetched (`http_errors`) and pages whose parser raised
an exception (`spider_errors`, with the `ScrapeSpiderErrors` alert).

A crawl whose process is killed leaves its run open; the spider's next crawl closes it as
`failed` with reason `lost`.

![ScrapeLowYield firing in Prometheus during the source-change drill](docs/images/prometheus-low-yield-firing.png)

## Quick start

```sh
sh scripts/init-secrets.sh            # generate database passwords into ./secrets (git-ignored)
cp .env.example .env                  # optional: schedule, crawl delay, ports, alert webhook
docker compose up -d --build          # PostgreSQL, migrations, scheduler, API on 127.0.0.1:8000
docker compose run --rm crawl books   # one crawl now (also: quotes, quotes_js)
open http://127.0.0.1:8000/docs
docker compose --profile monitoring up -d   # + Prometheus with the alert rules on :9090
```

Crawls run daily by default (`CRAWL_SCHEDULE`, cron syntax, UTC). `RUN_ON_START=books,quotes`
starts them once, one after the other, when the scheduler starts; an unknown name stops the
scheduler with an error.

### Upgrading from 1.0

The crawls now connect as their own database role, `crawler`, which can write rows but cannot
change, empty or drop tables. On a database created by an earlier version, create the role once
before the new migration runs:

```sh
docker compose stop scheduler
sh scripts/init-secrets.sh            # adds secrets/crawler_db_password, keeps the others
docker compose up -d --wait postgres
docker compose exec postgres bash /docker-entrypoint-initdb.d/20-create-crawler-role.sh
docker compose up -d --build
```

## API

| Endpoint | Filters |
|---|---|
| `GET /v1/books` | `category`, `q` (title), `min_price`, `max_price`, `min_rating`, `in_stock`, `sort` (`title`, `price`, `rating`, `-updated_at`, ...) |
| `GET /v1/books/{upc}` | |
| `GET /v1/categories` | books and average price per category |
| `GET /v1/quotes` | `author` (slug), `tag`, `q` (text), `source` (`quotes` / `quotes_js`) |
| `GET /v1/quotes/{id}`, `GET /v1/authors`, `GET /v1/authors/{slug}`, `GET /v1/tags` | |
| `GET /v1/runs` | `spider`, `status`, `low_yield` |
| `GET /health`, `GET /metrics` | |

Every list returns `items`, `total`, `page`, `page_size` and `pages` (`page_size` max 100).
The schema is committed as [docs/openapi.json](docs/openapi.json) and a test fails if it
drifts from the code.

![A filtered, sorted request in Swagger UI](docs/images/api-books-request.png)

## Configuration

| Variable | Default | |
|---|---|---|
| `CRAWL_SCHEDULE` | `books=0 3 * * *; quotes=20 3 * * *; quotes_js=40 3 * * *` | cron per spider, UTC |
| `CRAWL_DELAY` | `1.0` | minimum seconds between requests to one site |
| `LOW_YIELD_RATIO` / `BASELINE_RUNS` / `TREND_RUNS` | `0.5` / `5` / `30` | alert below 50 % of the usual rows: the highest median of 5 healthy runs in a row within the last 30 |
| `ALERT_WEBHOOK_URL` | empty | JSON POST for the low-yield alert (Slack relay, n8n, Alertmanager receiver...) |
| `DB_*`, `DB_PASSWORD_FILE` | | connection; secrets are read from files |

## Development

```sh
DEV_UID=$(id -u) docker compose --profile dev run --rm dev sh scripts/check.sh   # ruff, mypy, pytest + coverage
sh scripts/smoke.sh                                  # stack smoke test on a local copy of the site
sh scripts/source_change_drill.sh                    # the drill above, in a throwaway project
docker compose -f loadtest/compose.yaml run --rm k6 run -e RATE=50 /scripts/api.js
```

- **Tests** run on pages saved once by `scripts/fetch_fixtures.py`: parsing tests, integration
  tests on PostgreSQL, and end-to-end tests that start real `crawl` processes against a local
  HTTP copy of the sites, the JavaScript pages included (Chromium). One of them crawls a
  "redesigned" copy and expects the alert and the webhook.
- **CI** (GitHub Actions): lint, format, strict mypy, the full suite with coverage against
  PostgreSQL and Chromium, `promtool` tests of the alert rules, a Trivy scan of the API and crawler images,
  a Compose smoke test, `pip-audit`, gitleaks. CI never crawls the real sites.
- Dependencies are hash-locked (`scripts/lock.sh`) and base images pinned by digest.

```
src/scraping_to_api/
  spiders/      books, quotes, quotes_js (Playwright)
  crawl/        Scrapy settings, pipelines, run recorder
  models.py     pydantic models: raw strings -> typed rows
  store.py      upserts with change detection
  runs.py       run history, baseline, low-yield check, alert
  scheduler.py  cron scheduler (APScheduler), one process per crawl
  api/          FastAPI app, queries, schemas, metrics
  migrations/   SQL migrations
deploy/         PostgreSQL roles, Prometheus config + alert rules + rule tests
loadtest/       k6 script and Compose project
tests/          unit, integration and end-to-end tests; saved pages in tests/fixtures
```

## Limitations

- The two sources are practice sites; a real target needs its own terms-of-use and robots.txt
  check before any crawl, and its own selectors and models.
- Pagination is offset-based: fine for these table sizes, keyset pagination would suit
  millions of rows.
- The low-yield check compares row counts, not content; a source that keeps its layout but
  serves wrong values is caught only by validation rules.
- Measurements come from one lab VM shared with other services; they are not a benchmark.

## License

MIT
