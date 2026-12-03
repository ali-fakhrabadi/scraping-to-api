#!/bin/sh
# Source-change drill in a throwaway Compose project (its own database and Prometheus):
#   1. three crawls of the saved books pages (normal layout) build the baseline,
#   2. one crawl of a "redesigned" copy where the listing cards have a new class name,
#   3. wait for Prometheus to show ScrapeLowYield firing and record how long it took.
# Nothing here touches the real sites. Results: docs/results/source-change-drill.json
#
#   sh scripts/source_change_drill.sh
set -eu
cd "$(dirname "$0")/.."
export COMPOSE_PROJECT_NAME=scraping-to-api-drill
export API_BIND=127.0.0.1 API_PORT="${DRILL_API_PORT:-8095}"
export PROMETHEUS_BIND=127.0.0.1 PROMETHEUS_PORT="${DRILL_PROMETHEUS_PORT:-9096}"
PROM="http://127.0.0.1:$PROMETHEUS_PORT"
API="http://127.0.0.1:$API_PORT"
WORK=$(mktemp -d)
OUT=docs/results/source-change-drill.json

cleanup() {
    docker rm -f drill-normal drill-changed >/dev/null 2>&1 || true
    if [ "${DRILL_KEEP:-0}" != 1 ]; then docker compose --profile monitoring down -v >/dev/null 2>&1; fi
    rm -rf "$WORK"
}
trap cleanup EXIT

cp -r tests/fixtures/sites/books.toscrape.com "$WORK/normal"
cp -r tests/fixtures/sites/books.toscrape.com "$WORK/changed"
sed -i 's/product_pod/product-card/g' "$WORK"/changed/catalogue/page-*.html
chmod -R a+rX "$WORK"

docker compose --profile monitoring up -d --wait
for site in normal changed; do
    docker run -d --name "drill-$site" --network "${COMPOSE_PROJECT_NAME}_egress" \
        --network-alias "$site" -v "$WORK/$site:/site:ro" \
        scraping-to-api-crawler:local python3 -m http.server 8000 -d /site >/dev/null
done

crawl() {
    docker compose run --rm -e CRAWL_DELAY=0 -e CRAWL_LOG_LEVEL=WARNING crawl books \
        --start-url "http://$1:8000/catalogue/page-1.html" >/dev/null 2>&1 || echo "exit $?"
}
for i in 1 2 3; do crawl normal; echo "normal run $i: $(curl -fsS "$API/v1/runs?page_size=1" | grep -o '"rows_stored":[0-9]*')"; done
crawl changed
ended=$(date +%s)
echo "changed run: $(curl -fsS "$API/v1/runs?page_size=1" | grep -o '"rows_stored":[0-9]*,"baseline_rows":[0-9.]*,"low_yield":[a-z]*')"

firing=""
for _ in $(seq 1 60); do
    if curl -fsS "$PROM/api/v1/alerts" | grep -q '"alertname":"ScrapeLowYield".*"state":"firing"'; then
        firing=$(date +%s)
        break
    fi
    sleep 5
done
[ -n "$firing" ] || { echo "ScrapeLowYield did not fire within 5 minutes" >&2; exit 1; }
echo "ScrapeLowYield firing $((firing - ended)) s after the crawl ended"

mkdir -p docs/results
{
    printf '{\n  "drill_at": "%s",\n' "$(date -u +%FT%TZ)"
    printf '  "seconds_from_crawl_end_to_firing": %s,\n' "$((firing - ended))"
    printf '  "prometheus_scrape_and_eval_interval_seconds": 30,\n'
    printf '  "runs": %s,\n' "$(curl -fsS "$API/v1/runs?page_size=10")"
    printf '  "alerts": %s\n}\n' "$(curl -fsS "$PROM/api/v1/alerts")"
} > "$OUT"
echo "wrote $OUT"

if [ "${DRILL_SCREENSHOT:-1}" = 1 ]; then
    docker run --rm --network "${COMPOSE_PROJECT_NAME}_edge" -u "$(id -u)" -e HOME=/tmp \
        -e SHOTS=prometheus-firing -e PROMETHEUS_URL=http://prometheus:9090 \
        -v "$PWD:/repo" -w /repo --shm-size 512m scraping-to-api-dev:local \
        python3 scripts/screenshots.py
fi
