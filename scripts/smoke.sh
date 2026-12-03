#!/bin/sh
# Smoke test of a running Compose stack without touching the real sites:
# serves the saved books pages from a throwaway container, crawls them through the stack's own
# crawler image, then checks the API (as the read-only role) and the metrics.
#
#   docker compose up -d --build && sh scripts/smoke.sh
set -eu
cd "$(dirname "$0")/.."
PROJECT="${COMPOSE_PROJECT_NAME:-scraping-to-api}"
API="${SMOKE_API_URL:-http://127.0.0.1:${API_PORT:-8000}}"
FIXTURES="smoke-fixtures-$$"

cleanup() { docker rm -f "$FIXTURES" >/dev/null 2>&1 || true; }
trap cleanup EXIT

docker run -d --name "$FIXTURES" --network "${PROJECT}_egress" --network-alias fixtures \
    -v "$PWD/tests/fixtures/sites/books.toscrape.com:/site:ro" \
    scraping-to-api-crawler:local python3 -m http.server 8000 -d /site >/dev/null

for _ in $(seq 1 30); do
    curl -fsS "$API/health" >/dev/null 2>&1 && break
    sleep 2
done
curl -fsS "$API/health"; echo

docker compose run --rm -e CRAWL_DELAY=0 crawl books \
    --start-url http://fixtures:8000/catalogue/page-1.html

fail() { echo "SMOKE FAILED: $*" >&2; exit 1; }
books=$(curl -fsS "$API/v1/books?page_size=1")
echo "$books" | grep -q '"total":40' || fail "expected 40 books, got: $books"
curl -fsS "$API/v1/books/a897fe39b1053632" | grep -q '"title":"A Light in the Attic"' \
    || fail "book detail"
curl -fsS "$API/v1/runs?spider=books&page_size=1" | grep -q '"low_yield":false' || fail "runs"
curl -fsS "$API/metrics" | grep -q 'scrape_last_run_rows{spider="books"} 40.0' || fail "metrics"
status=$(curl -s -o /dev/null -w '%{http_code}' "$API/v1/books?page_size=1000")
[ "$status" = 422 ] || fail "page_size=1000 answered $status, expected 422"
echo "smoke test passed"
