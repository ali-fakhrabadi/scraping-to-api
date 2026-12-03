"""quotes.toscrape.com (static HTML): quotes on each page plus one item per author page."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import scrapy
from scrapy.http import Response

from scraping_to_api.spiders import SandboxSpider


def slug_from_path(path: str | None) -> str | None:
    if not path:
        return None
    return path.rstrip("/").rsplit("/", 1)[-1] or None


def parse_quotes(response: Response, source: str) -> Iterator[dict[str, Any]]:
    """Raw quote items from any page that lists ``div.quote`` blocks (static or rendered)."""
    for block in response.css("div.quote"):
        yield {
            "kind": "quote",
            "text": block.css("span.text::text").get(),
            "author_name": block.css("small.author::text").get(),
            "author_slug": slug_from_path(block.css("span a::attr(href)").get()),
            "tags": block.css("a.tag::text").getall(),
            "source": source,
            "url": response.url,
        }


def parse_author(response: Response) -> dict[str, Any]:
    description = " ".join(response.css("div.author-description ::text").getall())
    return {
        "kind": "author",
        "slug": slug_from_path(response.url),
        "name": response.css("h3.author-title::text").get(),
        "born_date": response.css("span.author-born-date::text").get(),
        "born_location": response.css("span.author-born-location::text").get(),
        "description": description,
        "url": response.url,
    }


class QuotesSpider(SandboxSpider):
    name = "quotes"
    default_start_url = "https://quotes.toscrape.com/"

    def parse(self, response: Response, **kwargs: Any) -> Iterator[dict[str, Any] | scrapy.Request]:
        yield from parse_quotes(response, self.name)
        # Scrapy's duplicate filter keeps each author page to one request per run.
        for href in response.css("div.quote span a::attr(href)").getall():
            yield self.make_request(response.urljoin(href), self.parse_author)
        next_page = response.css("li.next a::attr(href)").get()
        if next_page:
            yield self.make_request(response.urljoin(next_page), self.parse)

    def parse_author(self, response: Response) -> Iterator[dict[str, Any]]:
        yield parse_author(response)
