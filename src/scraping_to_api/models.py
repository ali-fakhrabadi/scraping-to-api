"""Validated records. Spiders yield raw strings; these models turn them into typed rows.

A raw item that cannot become a model is a validation failure: it is stored in
``validation_errors`` with the reasons and never reaches the data tables.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, ClassVar, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    HttpUrl,
    StringConstraints,
    computed_field,
    model_validator,
)

RATING_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
CURRENCY_SYMBOLS = {"£": "GBP", "$": "USD", "€": "EUR"}
# "51.77" or "1,234.50". Any other digit grouping ("1.234,50") does not match at all, so the
# record is rejected instead of being stored with a wrong price.
PRICE = re.compile(
    r"(?P<symbol>[£$€])\s*(?P<amount>(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?)(?![\d.,]*\d)"
)
IN_STOCK = re.compile(r"in stock\s*\((\d+) available\)", re.IGNORECASE)
OUT_OF_STOCK = re.compile(r"out of stock", re.IGNORECASE)
WHITESPACE = re.compile(r"\s+")
QUOTE_MARKS = "“”\"'‘’ "


def squash(value: Any) -> Any:
    """Collapse runs of whitespace; non-strings pass through to the type check."""
    if isinstance(value, str):
        return WHITESPACE.sub(" ", value).strip()
    return value


def empty_to_none(value: Any) -> Any:
    value = squash(value)
    return None if value == "" else value


def parse_price(value: Any) -> Any:
    """'£1,051.77' -> Decimal('1051.77'). Tolerates the 'Â£' mojibake some decoders produce."""
    if isinstance(value, str):
        match = PRICE.search(value)
        if not match:
            raise ValueError(f"no price in {value!r}")
        try:
            return Decimal(match["amount"].replace(",", ""))
        except InvalidOperation as exc:  # pragma: no cover - the regex only admits digits
            raise ValueError(f"bad price {value!r}") from exc
    return value


def parse_currency(value: Any) -> Any:
    if isinstance(value, str) and len(value) != 3:
        match = PRICE.search(value)
        if not match:
            raise ValueError(f"no currency in {value!r}")
        return CURRENCY_SYMBOLS[match["symbol"]]
    return value


def parse_availability(value: Any) -> Any:
    """'In stock (22 available)' -> 22, 'Out of stock' -> 0."""
    if isinstance(value, str):
        if match := IN_STOCK.search(value):
            return int(match[1])
        if OUT_OF_STOCK.search(value):
            return 0
        raise ValueError(f"unknown availability {value!r}")
    return value


def parse_rating(value: Any) -> Any:
    """'star-rating Three' or 'Three' -> 3."""
    if isinstance(value, str):
        for word in value.lower().split():
            if word in RATING_WORDS:
                return RATING_WORDS[word]
        raise ValueError(f"no rating word in {value!r}")
    return value


def parse_born_date(value: Any) -> Any:
    """'March 14, 1879' -> date(1879, 3, 14)."""
    value = empty_to_none(value)
    if isinstance(value, str):
        return datetime.strptime(value, "%B %d, %Y").date()  # noqa: DTZ007 - a calendar date
    return value


def strip_location(value: Any) -> Any:
    value = empty_to_none(value)
    if isinstance(value, str) and value.lower().startswith("in "):
        value = value[3:].strip()
    return value


def strip_quote_marks(value: Any) -> Any:
    value = squash(value)
    return value.strip(QUOTE_MARKS) if isinstance(value, str) else value


def normalise_tags(value: Any) -> Any:
    if isinstance(value, str):
        value = value.split(",")
    if isinstance(value, list):
        tags = [squash(tag).lower() for tag in value if isinstance(tag, str) and squash(tag)]
        return sorted(set(tags))
    return value


def slugify(name: str) -> str:
    """The sites' own author slug rule: 'J.K. Rowling' -> 'J-K-Rowling',
    "Madeleine L'Engle" -> 'Madeleine-LEngle' (apostrophes are dropped, not separators)."""
    # Non-ASCII characters (accents, the typographic apostrophe) vanish in the ASCII step.
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    ascii_name = ascii_name.replace("'", "")
    return re.sub(r"[^A-Za-z0-9]+", "-", ascii_name).strip("-")


def fingerprint(*parts: str) -> str:
    normalised = "\x1f".join(WHITESPACE.sub(" ", part).strip().casefold() for part in parts)
    return hashlib.sha256(normalised.encode("utf-8")).hexdigest()[:24]


Text = Annotated[str, BeforeValidator(squash), StringConstraints(min_length=1, max_length=2000)]
LongText = Annotated[
    Annotated[str, StringConstraints(max_length=20_000)] | None, BeforeValidator(empty_to_none)
]
Money = Annotated[
    Decimal, BeforeValidator(parse_price), Field(gt=0, max_digits=10, decimal_places=2)
]
Url = HttpUrl


class Record(BaseModel):
    """Common behaviour: strict shape, stable content hash for change detection."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    kind: ClassVar[str]
    hash_exclude: ClassVar[set[str]] = set()

    def row(self) -> dict[str, Any]:
        data = self.model_dump(mode="json")
        data["content_hash"] = hashlib.sha256(
            json.dumps(
                {k: v for k, v in data.items() if k not in self.hash_exclude},
                sort_keys=True,
                ensure_ascii=False,
            ).encode("utf-8")
        ).hexdigest()
        # Keep exact types for the database where JSON mode would turn them into strings.
        for name in self.__class__.model_fields:
            value = getattr(self, name)
            if isinstance(value, Decimal | date | list):
                data[name] = value
        return data


class Book(Record):
    kind: ClassVar[str] = "book"

    upc: Annotated[str, BeforeValidator(squash), StringConstraints(pattern=r"^[0-9a-f]{16}$")]
    title: Text
    category: Annotated[
        str, BeforeValidator(squash), StringConstraints(min_length=1, max_length=100)
    ]
    price: Money
    price_excl_tax: Annotated[Decimal, BeforeValidator(parse_price), Field(ge=0, decimal_places=2)]
    tax: Annotated[Decimal, BeforeValidator(parse_price), Field(ge=0, decimal_places=2)]
    currency: Annotated[Literal["GBP", "USD", "EUR"], BeforeValidator(parse_currency)]
    availability: Annotated[int, BeforeValidator(parse_availability), Field(ge=0, le=100_000)]
    rating: Annotated[int, BeforeValidator(parse_rating), Field(ge=1, le=5)]
    review_count: Annotated[int, BeforeValidator(squash), Field(ge=0)]
    description: LongText = None
    image_url: Url
    url: Url

    @model_validator(mode="after")
    def price_adds_up(self) -> Book:
        if self.price_excl_tax + self.tax != self.price:
            raise ValueError(
                f"price {self.price} != price excl. tax {self.price_excl_tax} + tax {self.tax}"
            )
        return self

    @computed_field  # type: ignore[prop-decorator]
    @property
    def in_stock(self) -> bool:
        return self.availability > 0

    def row(self) -> dict[str, Any]:
        data = super().row()
        data.pop("in_stock")
        return data


class Author(Record):
    kind: ClassVar[str] = "author"

    slug: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9-]+$", max_length=200)]
    name: Text
    born_date: Annotated[date | None, BeforeValidator(parse_born_date)] = None
    born_location: Annotated[str | None, BeforeValidator(strip_location)] = None
    description: LongText = None
    url: Url


class Quote(Record):
    kind: ClassVar[str] = "quote"
    # The same quote seen by another spider or on another page must hash the same.
    hash_exclude: ClassVar[set[str]] = {"source", "url"}

    text: Annotated[str, BeforeValidator(strip_quote_marks), StringConstraints(min_length=1)]
    author_name: Text
    author_slug: Annotated[
        str | None, StringConstraints(pattern=r"^[A-Za-z0-9-]+$", max_length=200)
    ] = None
    tags: Annotated[
        list[Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]*$", max_length=60)]],
        BeforeValidator(normalise_tags),
        Field(max_length=50),
    ] = Field(default_factory=list)
    source: Annotated[str, StringConstraints(min_length=1)]
    url: Url

    @model_validator(mode="after")
    def fill_slug(self) -> Quote:
        if self.author_slug is None:
            object.__setattr__(self, "author_slug", slugify(self.author_name))
        return self

    @computed_field  # type: ignore[prop-decorator]
    @property
    def id(self) -> str:
        return fingerprint(self.text, self.author_name)


MODELS: dict[str, type[Record]] = {model.kind: model for model in (Book, Author, Quote)}


def natural_key(record: Record) -> tuple[str, str]:
    """The identity used for de-duplication inside a run and for upserts."""
    if isinstance(record, Book):
        return ("book", record.upc)
    if isinstance(record, Author):
        return ("author", record.slug)
    if isinstance(record, Quote):
        return ("quote", record.id)
    raise TypeError(type(record).__name__)  # pragma: no cover
