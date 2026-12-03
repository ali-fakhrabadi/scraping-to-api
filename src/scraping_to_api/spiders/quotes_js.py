"""quotes.toscrape.com/js/: the quotes only exist after JavaScript runs, so pages load in Chromium.

Playwright renders each page; images, stylesheets, fonts and media are not downloaded, which
keeps the load on the site close to the static spider's.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import scrapy
from scrapy.http import Response

from scraping_to_api.spiders import SandboxSpider
from scraping_to_api.spiders.quotes import parse_quotes

SKIPPED_RESOURCES = frozenset({"image", "stylesheet", "font", "media"})


def skip_heavy_resources(request: Any) -> bool:
    """PLAYWRIGHT_ABORT_REQUEST hook: True aborts the browser's sub-request."""
    return bool(request.resource_type in SKIPPED_RESOURCES)


class QuotesJsSpider(SandboxSpider):
    name = "quotes_js"
    default_start_url = "https://quotes.toscrape.com/js/"
    custom_settings = {
        "DOWNLOAD_HANDLERS": {
            "http": "scrapy_playwright.handler.ScrapyPlaywrightDownloadHandler",
            "https": "scrapy_playwright.handler.ScrapyPlaywrightDownloadHandler",
        },
        "PLAYWRIGHT_BROWSER_TYPE": "chromium",
        "PLAYWRIGHT_LAUNCH_OPTIONS": {"headless": True},
        "PLAYWRIGHT_ABORT_REQUEST": skip_heavy_resources,
        "PLAYWRIGHT_DEFAULT_NAVIGATION_TIMEOUT": 30_000,
        "PLAYWRIGHT_MAX_CONTEXTS": 1,
        "PLAYWRIGHT_MAX_PAGES_PER_CONTEXT": 1,
    }

    def make_request(self, url: str, callback: Any) -> scrapy.Request:
        # Only these requests go through the browser; robots.txt uses the plain HTTP client.
        return scrapy.Request(url, callback=callback, meta={"playwright": True})

    def parse(self, response: Response, **kwargs: Any) -> Iterator[dict[str, Any] | scrapy.Request]:
        yield from parse_quotes(response, self.name)
        next_page = response.css("li.next a::attr(href)").get()
        if next_page:
            yield self.make_request(response.urljoin(next_page), self.parse)
