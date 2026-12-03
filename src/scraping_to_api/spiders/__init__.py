"""Spiders for the scraping sandboxes books.toscrape.com and quotes.toscrape.com."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from typing import Any, ClassVar
from urllib.parse import urlsplit

import scrapy


class SandboxSpider(scrapy.Spider):
    """A spider whose start URL can point at a local copy of the site (tests, demos)."""

    default_start_url: ClassVar[str]

    def __init__(self, *args: Any, start_url: str | None = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.start_url = start_url or self.default_start_url
        host = urlsplit(self.start_url).hostname
        if not host:
            raise ValueError(f"start_url has no host: {self.start_url!r}")
        self.allowed_domains = [host]

    def make_request(self, url: str, callback: Any) -> scrapy.Request:
        return scrapy.Request(url, callback=callback)

    def start_requests(self) -> Iterator[scrapy.Request]:
        yield self.make_request(self.start_url, self.parse)

    async def start(self) -> AsyncIterator[scrapy.Request]:
        for request in self.start_requests():
            yield request
