"""Parsing tests on saved pages: no network, no database."""

from __future__ import annotations

from pathlib import Path

import pytest
import scrapy

from conftest import BOOKS_SITE, QUOTES_SITE, html_response
from scraping_to_api.models import Author, Book, Quote
from scraping_to_api.spiders.books import BooksSpider
from scraping_to_api.spiders.quotes import QuotesSpider, slug_from_path
from scraping_to_api.spiders.quotes_js import QuotesJsSpider, skip_heavy_resources

BOOKS = "https://books.toscrape.com/catalogue/"
QUOTES = "https://quotes.toscrape.com"


def test_listing_page_follows_every_book_and_the_next_page() -> None:
    spider = BooksSpider()
    response = html_response(BOOKS_SITE / "catalogue" / "page-1.html", BOOKS + "page-1.html")
    requests = list(spider.parse(response))
    details = [r for r in requests if r.callback == spider.parse_book]
    pages = [r for r in requests if r.callback == spider.parse]
    assert len(details) == 20
    assert details[0].url == BOOKS + "a-light-in-the-attic_1000/index.html"
    assert [r.url for r in pages] == [BOOKS + "page-2.html"]


def test_last_listing_page_has_no_next_page() -> None:
    spider = BooksSpider()
    response = html_response(BOOKS_SITE / "catalogue" / "page-2.html", BOOKS + "page-2.html")
    requests = list(spider.parse(response))
    assert len(requests) == 20
    assert all(r.callback == spider.parse_book for r in requests)


def test_book_page_yields_a_valid_book() -> None:
    url = BOOKS + "a-light-in-the-attic_1000/index.html"
    response = html_response(
        BOOKS_SITE / "catalogue" / "a-light-in-the-attic_1000" / "index.html", url
    )
    (item,) = list(BooksSpider().parse_book(response))
    assert item["kind"] == "book"
    book = Book.model_validate({k: v for k, v in item.items() if k != "kind"})
    assert book.upc == "a897fe39b1053632"
    assert book.title == "A Light in the Attic"
    assert book.category == "Poetry"
    assert str(book.price) == "51.77"
    assert book.availability == 22
    assert book.rating == 3
    assert str(book.image_url).startswith("https://books.toscrape.com/media/cache/")
    assert book.description and book.description.startswith("It's hard to imagine")


@pytest.mark.parametrize(
    "page", sorted(p.parent.name for p in (BOOKS_SITE / "catalogue").glob("*_*/index.html"))
)
def test_every_saved_book_page_validates(page: str) -> None:
    url = f"{BOOKS}{page}/index.html"
    (item,) = list(
        BooksSpider().parse_book(html_response(BOOKS_SITE / "catalogue" / page / "index.html", url))
    )
    Book.model_validate({k: v for k, v in item.items() if k != "kind"})


def test_redesigned_listing_finds_no_books(changed_books_site: Path) -> None:
    """The source-change case: the crawl 'works' but the selectors match nothing."""
    response = html_response(
        changed_books_site / "catalogue" / "page-1.html", BOOKS + "page-1.html"
    )
    requests = list(BooksSpider().parse(response))
    assert [r.url for r in requests] == [BOOKS + "page-2.html"]


def test_quotes_page_yields_quotes_authors_and_next_page() -> None:
    spider = QuotesSpider()
    response = html_response(QUOTES_SITE / "index.html", QUOTES + "/")
    output = list(spider.parse(response))
    quotes = [o for o in output if isinstance(o, dict)]
    requests = [o for o in output if isinstance(o, scrapy.Request)]
    assert len(quotes) == 10
    first = Quote.model_validate({k: v for k, v in quotes[0].items() if k != "kind"})
    assert first.author_name == "Albert Einstein"
    assert first.author_slug == "Albert-Einstein"
    assert first.tags == ["change", "deep-thoughts", "thinking", "world"]
    assert first.text.startswith("The world as we have created it")
    author_urls = {r.url for r in requests if r.callback == spider.parse_author}
    assert QUOTES + "/author/Albert-Einstein" in author_urls
    assert [r.url for r in requests if r.callback == spider.parse] == [QUOTES + "/page/2/"]


def test_author_page_yields_a_valid_author() -> None:
    url = QUOTES + "/author/Albert-Einstein/"
    response = html_response(QUOTES_SITE / "author" / "Albert-Einstein" / "index.html", url)
    (item,) = list(QuotesSpider().parse_author(response))
    author = Author.model_validate({k: v for k, v in item.items() if k != "kind"})
    assert author.slug == "Albert-Einstein"
    assert author.name == "Albert Einstein"
    assert str(author.born_date) == "1879-03-14"
    assert author.born_location == "Ulm, Germany"
    assert author.description and author.description.startswith("In 1879, Albert Einstein")


def test_js_page_has_no_quotes_without_a_browser() -> None:
    """Why the JS spider needs Playwright: the raw HTML holds only a script."""
    response = html_response(QUOTES_SITE / "js" / "index.html", QUOTES + "/js/")
    items = [o for o in QuotesJsSpider().parse(response) if isinstance(o, dict)]
    assert items == []
    assert "var data = [" in response.text


def test_js_spider_sends_requests_through_the_browser() -> None:
    spider = QuotesJsSpider()
    (start,) = list(spider.start_requests())
    assert start.meta["playwright"] is True
    response = html_response(QUOTES_SITE / "js" / "index.html", QUOTES + "/js/")
    (next_page,) = [o for o in spider.parse(response) if isinstance(o, scrapy.Request)]
    assert next_page.url == QUOTES + "/js/page/2/"
    assert next_page.meta["playwright"] is True


@pytest.mark.parametrize(
    ("resource_type", "skipped"),
    [("image", True), ("stylesheet", True), ("font", True), ("script", False), ("document", False)],
)
def test_browser_skips_heavy_resources(resource_type: str, skipped: bool) -> None:
    class FakeRequest:
        def __init__(self, kind: str) -> None:
            self.resource_type = kind

    assert skip_heavy_resources(FakeRequest(resource_type)) is skipped


def test_start_url_can_point_at_a_local_copy() -> None:
    spider = BooksSpider(start_url="http://127.0.0.1:8123/catalogue/page-1.html")
    assert spider.allowed_domains == ["127.0.0.1"]
    with pytest.raises(ValueError, match="no host"):
        BooksSpider(start_url="not-a-url")


@pytest.mark.parametrize(
    ("path", "slug"),
    [
        ("/author/Albert-Einstein", "Albert-Einstein"),
        ("/author/J-K-Rowling/", "J-K-Rowling"),
        (None, None),
        ("/", None),
    ],
)
def test_slug_from_path(path: str | None, slug: str | None) -> None:
    assert slug_from_path(path) == slug
