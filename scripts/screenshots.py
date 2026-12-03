"""README screenshots of a running stack, taken with the dev image's Chromium.

    docker run --rm --network scraping-to-api_edge -u "$(id -u)" -e HOME=/tmp \
        -v "$PWD:/repo" -w /repo scraping-to-api-dev:local python3 scripts/screenshots.py

Writes docs/images/{swagger-ui,api-books-request,prometheus-alerts}.png; with
SHOTS=prometheus-firing (used by scripts/source_change_drill.sh) the firing low-yield alert.
"""

from __future__ import annotations

import os
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

API = os.environ.get("API_URL", "http://api:8000")
PROMETHEUS = os.environ.get("PROMETHEUS_URL", "http://prometheus:9090")
OUT = Path("docs/images")


def swagger(page: Page) -> None:
    page.goto(f"{API}/docs", wait_until="networkidle")
    page.wait_for_selector(".opblock")
    page.screenshot(path=OUT / "swagger-ui.png", full_page=False)

    block = page.locator("#operations-books-list_books_v1_books_get")
    block.locator(".opblock-summary").click()
    block.get_by_role("button", name="Try it out").click()
    for name, value in (("category", "Mystery"), ("min_rating", "4"), ("page_size", "3")):
        block.locator(f"tr[data-param-name='{name}'] input").fill(value)
    block.locator("tr[data-param-name='sort'] select").select_option("-price")
    block.get_by_role("button", name="Execute").click()
    block.locator(".live-responses-table .response-col_status").first.wait_for()
    page.wait_for_timeout(500)
    # Only the live answer: curl, request URL, status and the start of the JSON body.
    block.locator(".responses-inner > div").first.screenshot(path=OUT / "api-books-request.png")


def prometheus(page: Page) -> None:
    # Prometheus keeps polling, so the page never goes network-idle.
    page.goto(f"{PROMETHEUS}/alerts", wait_until="load")
    page.get_by_text("ScrapeLowYield").first.wait_for(timeout=20_000)
    page.wait_for_timeout(1000)
    page.screenshot(path=OUT / "prometheus-alerts.png", full_page=False)


def prometheus_firing(page: Page) -> None:
    """During the source-change drill: the low-yield alert, expanded."""
    page.goto(f"{PROMETHEUS}/alerts", wait_until="load")
    page.get_by_text("ScrapeLowYield").first.click()
    page.get_by_text("scrape_last_run_low_yield == 1").first.wait_for(timeout=20_000)
    page.wait_for_timeout(1000)
    page.screenshot(path=OUT / "prometheus-low-yield-firing.png", full_page=False)


SHOTS = {"swagger": swagger, "prometheus": prometheus, "prometheus-firing": prometheus_firing}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    wanted = os.environ.get("SHOTS", "swagger").split(",")
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
        for name in wanted:
            SHOTS[name.strip()](page)
        browser.close()
    for name in sorted(OUT.glob("*.png")):
        print(name, name.stat().st_size)


if __name__ == "__main__":
    main()
