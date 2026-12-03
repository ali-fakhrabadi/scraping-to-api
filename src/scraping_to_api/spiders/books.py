"""books.toscrape.com: catalogue pages -> one item per book detail page."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import scrapy
from scrapy.http import Response

from scraping_to_api.spiders import SandboxSpider


def detail_table(response: Response) -> dict[str, str]:
    table: dict[str, str] = {}
    for row in response.css("table.table tr"):
        key = row.css("th::text").get()
        value = row.css("td::text").get()
        if key and value is not None:
            table[key.strip()] = value.strip()
    return table


def parse_book(response: Response) -> dict[str, Any]:
    """Raw strings from a book page; the Book model validates and converts them."""
    table = detail_table(response)
    image = response.css("#product_gallery img::attr(src)").get()
    return {
        "kind": "book",
        "url": response.url,
        "upc": table.get("UPC"),
        "title": response.css("div.product_main h1::text").get(),
        "category": response.xpath('//ul[@class="breadcrumb"]/li[last()-1]/a/text()').get(),
        "price": table.get("Price (incl. tax)"),
        "price_excl_tax": table.get("Price (excl. tax)"),
        "tax": table.get("Tax"),
        "currency": table.get("Price (incl. tax)"),
        "availability": table.get("Availability"),
        "rating": response.css("div.product_main p.star-rating::attr(class)").get(),
        "review_count": table.get("Number of reviews"),
        "description": response.css("#product_description + p::text").get(),
        "image_url": response.urljoin(image) if image else None,
    }


class BooksSpider(SandboxSpider):
    name = "books"
    default_start_url = "https://books.toscrape.com/catalogue/page-1.html"

    def parse(self, response: Response, **kwargs: Any) -> Iterator[scrapy.Request]:
        """A catalogue page: follow every book, then the next page."""
        for href in response.css("article.product_pod h3 a::attr(href)").getall():
            yield self.make_request(response.urljoin(href), self.parse_book)
        next_page = response.css("li.next a::attr(href)").get()
        if next_page:
            yield self.make_request(response.urljoin(next_page), self.parse)

    def parse_book(self, response: Response) -> Iterator[dict[str, Any]]:
        yield parse_book(response)
