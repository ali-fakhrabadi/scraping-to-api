from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from scraping_to_api.models import (
    Author,
    Book,
    Quote,
    fingerprint,
    natural_key,
    parse_currency,
    parse_price,
    slugify,
)

BOOK = {
    "url": "https://books.toscrape.com/catalogue/a-light-in-the-attic_1000/index.html",
    "upc": "a897fe39b1053632",
    "title": "  A Light in the\n Attic ",
    "category": "Poetry",
    "price": "£51.77",
    "price_excl_tax": "£51.77",
    "tax": "£0.00",
    "currency": "£51.77",
    "availability": "In stock (22 available)",
    "rating": "star-rating Three",
    "review_count": "0",
    "description": "It's hard to imagine a world without A Light in the Attic.",
    "image_url": "https://books.toscrape.com/media/cache/fe/72/fe72f0532301ec28892ae79a629a293c.jpg",
}


def test_book_converts_raw_strings() -> None:
    book = Book.model_validate(BOOK)
    assert book.title == "A Light in the Attic"
    assert book.price == Decimal("51.77")
    assert book.currency == "GBP"
    assert book.availability == 22
    assert book.in_stock is True
    assert book.rating == 3
    assert book.review_count == 0
    assert natural_key(book) == ("book", "a897fe39b1053632")


def test_book_tolerates_mojibake_pound_sign() -> None:
    book = Book.model_validate({**BOOK, "price": "Â£51.77", "price_excl_tax": "Â£51.77"})
    assert book.price == Decimal("51.77")


@pytest.mark.parametrize(
    ("text", "price"),
    [
        ("£1,234.50", "1234.50"),
        ("£1234.50", "1234.50"),
        ("£1,250", "1250"),
        ("£12,345,678.9", "12345678.9"),
        ("£12.50, 3 left", "12.50"),
    ],
)
def test_parse_price_reads_the_whole_amount(text: str, price: str) -> None:
    assert parse_price(text) == Decimal(price)
    assert parse_currency(text) == "GBP"


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        ("upc", "not-a-upc", "string_pattern_mismatch"),
        ("price", "free", "value_error"),
        ("price", "£0.00", "greater_than"),
        ("price", "£1.234,50", "value_error"),  # other digit grouping: reject, never guess
        ("price", "£1,23", "value_error"),
        ("price", "£1,2345.00", "value_error"),
        ("rating", "star-rating Six", "value_error"),
        ("availability", "Available soon", "value_error"),
        ("title", None, "string_type"),
        ("image_url", "not a url", "url_parsing"),
    ],
)
def test_book_rejects_bad_values(field: str, value: object, error: str) -> None:
    with pytest.raises(ValidationError) as info:
        Book.model_validate({**BOOK, field: value})
    assert error in {e["type"] for e in info.value.errors()}


def test_book_price_must_add_up() -> None:
    with pytest.raises(ValidationError, match="price 51.77 != price excl. tax 50.00"):
        Book.model_validate({**BOOK, "price_excl_tax": "£50.00"})


def test_book_rejects_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        Book.model_validate({**BOOK, "colour": "blue"})


def test_out_of_stock_and_missing_description() -> None:
    book = Book.model_validate({**BOOK, "availability": "Out of stock", "description": "  "})
    assert book.availability == 0
    assert book.in_stock is False
    assert book.description is None


def test_book_row_hash_changes_with_content() -> None:
    first = Book.model_validate(BOOK).row()
    same = Book.model_validate(BOOK).row()
    cheaper = Book.model_validate({**BOOK, "price": "£40.00", "price_excl_tax": "£40.00"}).row()
    assert first["content_hash"] == same["content_hash"]
    assert first["content_hash"] != cheaper["content_hash"]
    assert isinstance(first["price"], Decimal)


def test_quote_normalises_text_tags_and_slug() -> None:
    quote = Quote.model_validate(
        {
            "text": "“The world as we have created it is a process of our thinking.”",
            "author_name": "J.K. Rowling",
            "tags": ["Change", " deep-thoughts", "change"],
            "source": "quotes_js",
            "url": "https://quotes.toscrape.com/js/",
        }
    )
    assert quote.text == "The world as we have created it is a process of our thinking."
    assert quote.tags == ["change", "deep-thoughts"]
    assert quote.author_slug == "J-K-Rowling"
    assert quote.id == fingerprint(quote.text, "J.K. Rowling")


def test_same_quote_from_two_spiders_has_same_id_and_hash() -> None:
    raw = {"text": "“Hello.”", "author_name": "A B", "tags": "x,y"}
    static = Quote.model_validate({**raw, "source": "quotes", "url": "https://q.example/"})
    rendered = Quote.model_validate({**raw, "source": "quotes_js", "url": "https://q.example/js/"})
    assert static.id == rendered.id
    assert static.row()["content_hash"] == rendered.row()["content_hash"]


def test_quote_rejects_bad_tag() -> None:
    with pytest.raises(ValidationError):
        Quote.model_validate(
            {
                "text": "x",
                "author_name": "A",
                "tags": ["no spaces"],
                "source": "q",
                "url": "https://q.example/",
            }
        )


def test_author_parses_birth_details() -> None:
    author = Author.model_validate(
        {
            "slug": "Albert-Einstein",
            "name": "Albert Einstein ",
            "born_date": "March 14, 1879",
            "born_location": "in Ulm, Germany",
            "description": "  In 1879, Albert Einstein was born in Ulm.  ",
            "url": "https://quotes.toscrape.com/author/Albert-Einstein/",
        }
    )
    assert author.born_date == date(1879, 3, 14)
    assert author.born_location == "Ulm, Germany"
    assert author.description == "In 1879, Albert Einstein was born in Ulm."
    assert natural_key(author) == ("author", "Albert-Einstein")


def test_author_rejects_bad_date() -> None:
    with pytest.raises(ValidationError):
        Author.model_validate(
            {"slug": "X", "name": "X", "born_date": "sometime", "url": "https://q.example/"}
        )


@pytest.mark.parametrize(
    ("name", "slug"),
    [
        ("J.K. Rowling", "J-K-Rowling"),
        ("Thomas A. Edison", "Thomas-A-Edison"),
        ("Alexandre Dumas fils", "Alexandre-Dumas-fils"),
        ("Gabriel García Márquez", "Gabriel-Garcia-Marquez"),
        # Found by the first live crawl: the JS pages have no author link, and the site drops
        # apostrophes from slugs instead of turning them into a dash.
        ("Madeleine L'Engle", "Madeleine-LEngle"),
        ("Madeleine L’Engle", "Madeleine-LEngle"),
    ],
)
def test_slugify_matches_site_slugs(name: str, slug: str) -> None:
    assert slugify(name) == slug
