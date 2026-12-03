# Measured results

Measured on 2026-12-03 on a lab VM (Debian 12, 10 vCPU, 9.7 GB RAM, shared with other
services), with the Compose stack from this repository. Every number below is in one of the
JSON files in this folder.

| File | What |
|---|---|
| [`crawl-results.json`](crawl-results.json) | Every live crawl run (from `crawl_runs`) and data checks, written by `scripts/results.py` |
| [`source-change-drill.json`](source-change-drill.json) | The source-change drill: run history and Prometheus alerts, written by `scripts/source_change_drill.sh` |
| [`loadtest-50rps.json`](loadtest-50rps.json), [`loadtest-200rps.json`](loadtest-200rps.json) | k6 summaries, written by `loadtest/api.js` |

## Live crawls at the polite rate

Settings for every run: robots.txt obeyed, one request at a time per site, at least 1 s between
requests (AutoThrottle on top), User-Agent
`scraping-to-api/0.1.0 (+https://github.com/ali-fakhrabadi/scraping-to-api)`.
"Pages" excludes `robots.txt` (both sites answer 404 for it, which Scrapy treats as "allow all").

| Run | Spider | Pages | Time | Pages/min | Items | Invalid | New | Updated | Unchanged |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | quotes (static + 50 author pages) | 60 | 168.3 s | 21.4 | 150 | 0 | 150 | 0 | 0 |
| 2 | books | 1,050 | 1,058.4 s | **59.5** | 1,000 | 0 | 1,000 | 0 | 0 |
| 3 | quotes_js (Chromium) | 10 | 16.6 s | 36.1 | 100 | 0 | 0 | 1 | 99 |
| 4 | quotes_js (Chromium) | 10 | 41.6 s | 14.4 | 100 | 0 | 0 | 1 | 99 |
| 5 | books | 1,050 | 1,066.5 s | **59.1** | 1,000 | 0 | 0 | 0 | 1,000 |
| 6 | quotes | 60 | 121.0 s | 29.8 | 150 | 0 | 0 | 0 | 150 |

- **Pages per minute:** 59.5 and 59.1 for the 1,050-page books crawl. The ceiling at a 1 s
  delay is 60, so the crawl spends almost all its time waiting politely, not downloading.
  The quotes spiders are slower because AutoThrottle stretched the delay when the site answered
  more slowly (author pages), and the JavaScript spider includes Chromium start-up.
- **Rows:** 1,000 books in 50 categories, 100 quotes, 50 authors. Every quote's author has a
  row (`quotes_without_author_row: 0`); all 100 quotes were found by both the static and the
  JavaScript spider and are stored once (`quotes_seen_by_both_spiders: 100`).
- **Validation failure rate:** 0 of 2,500 scraped items (0 %) across the six runs; no HTTP
  errors. Two books have no description, which the model allows (stored as null).
- **Change detection:** the second books run found all 1,000 rows unchanged (no writes beyond
  `last_seen_at`), and so did the second static quotes run (150 of 150).

### A real data-quality bug the first crawl found

Runs 3 and 4 each show one *updated* quote. The JavaScript pages have no author link, so the
spider derives the author slug from the name. The site turns `Madeleine L'Engle` into
`Madeleine-LEngle` (it drops apostrophes), but the first rule produced `Madeleine-L-Engle`,
a slug with no author row. Run 3 wrote that wrong slug over the right one. The rule was fixed
and tested (`test_slugify_matches_site_slugs`); run 4 (after the fix) wrote the right slug back,
which is its one update, and the static run 6 then found all 150 rows unchanged.

## Source-change drill

`scripts/source_change_drill.sh` runs in its own throwaway Compose project (own database and
Prometheus). Three crawls of the saved books pages store 40 rows each; then a copy whose listing
cards were renamed (`product_pod` -> `product-card`) is crawled. The crawl "succeeds" but stores
0 rows: the run is marked low yield (baseline 40, threshold 50 %), the crawl exits with code 2,
and Prometheus shows `ScrapeLowYield` firing **16 s** after the crawl ended (25 s in an earlier
attempt the same day; the scrape and evaluation intervals are 30 s, so it can take up to about
a minute). Screenshot: [`../images/prometheus-low-yield-firing.png`](../images/prometheus-low-yield-firing.png).
The same scenario runs in CI as `test_source_change_raises_low_yield_alert`, which also checks
the webhook payload.

## API latency (k6)

`loadtest/compose.yaml` runs k6 2.3.0 in its own Compose project on the stack's network,
against the API container (2 uvicorn workers, read-only database role) with the database
above. Mix: book pages (25 %), category + rating + sort (20 %), title search (10 %), book detail
(15 %), quotes by tag (15 %), author detail (10 %), run history (5 %). 60 s per rate, constant
arrival rate.

| Rate | Requests | Failed | Dropped | p50 | p90 | p95 | p99 | max |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 50/s | 3,006 | 0 | 0 | 5.1 ms | 15.2 ms | **16.8 ms** | 19.6 ms | 36.9 ms |
| 200/s | 12,006 | 0 | 0 | 4.8 ms | 15.3 ms | **18.0 ms** | 23.4 ms | 56.3 ms |

## Tests

The test count and coverage are printed by every CI run (job "Lint, types, tests"); the last
local run of `scripts/check.sh` on the lab VM: 128 tests passed, 97.4 % line and branch
coverage (the end-to-end crawls run in subprocesses and are measured too).
