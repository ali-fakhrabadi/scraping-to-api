"""Response models (they define the OpenAPI schema)."""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Page[T](Out):
    items: list[T]
    total: int = Field(description="Rows matching the filters, across all pages.")
    page: int
    page_size: int
    pages: int


class BookSummary(Out):
    upc: str = Field(examples=["a897fe39b1053632"])
    title: str
    category: str
    price: float = Field(description="Price including tax.", examples=[51.77])
    currency: str = Field(examples=["GBP"])
    availability: int = Field(description="Copies in stock.")
    in_stock: bool
    rating: int = Field(ge=1, le=5)
    review_count: int
    image_url: str
    url: str
    updated_at: datetime = Field(description="Last time the scraped content changed.")


class Book(BookSummary):
    price_excl_tax: float
    tax: float
    description: str | None
    first_seen_at: datetime
    last_seen_at: datetime


class Category(Out):
    name: str
    books: int
    average_price: float


class AuthorRef(Out):
    name: str
    slug: str


class Quote(Out):
    id: str = Field(description="Fingerprint of the normalised text and author.")
    text: str
    author: AuthorRef
    tags: list[str]
    sources: list[str] = Field(description="Spiders that found this quote.")
    url: str
    first_seen_at: datetime
    updated_at: datetime


class AuthorSummary(Out):
    slug: str
    name: str
    born_date: date | None
    born_location: str | None
    quote_count: int
    url: str


class Author(AuthorSummary):
    description: str | None
    updated_at: datetime


class Tag(Out):
    tag: str
    quotes: int


class Run(Out):
    id: int
    spider: str
    status: str
    finish_reason: str | None
    started_at: datetime
    finished_at: datetime | None
    duration_seconds: float | None
    pages: int
    pages_per_minute: float | None
    http_errors: int
    spider_errors: int
    items_scraped: int
    items_invalid: int
    duplicates: int
    inserted: int
    updated: int
    unchanged: int
    rows_stored: int
    baseline_rows: float | None
    low_yield: bool
    alert_sent: bool
    accepted: bool


class Health(Out):
    status: str
    database: str


class BookSort(StrEnum):
    by_title = "title"
    by_title_desc = "-title"
    by_price = "price"
    by_price_desc = "-price"
    by_rating = "rating"
    by_rating_desc = "-rating"
    by_updated_desc = "-updated_at"
