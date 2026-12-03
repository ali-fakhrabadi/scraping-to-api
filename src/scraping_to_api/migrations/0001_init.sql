-- Schema for the scraped data, the run history and rejected items.
-- Natural keys come from the source (UPC, author slug) or from a content fingerprint (quotes),
-- so re-running a crawl updates rows instead of adding copies.

CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE TABLE crawl_runs (
    id              bigserial PRIMARY KEY,
    spider          text        NOT NULL,
    started_at      timestamptz NOT NULL DEFAULT now(),
    finished_at     timestamptz,
    status          text        NOT NULL DEFAULT 'running'
                    CHECK (status IN ('running', 'finished', 'failed')),
    finish_reason   text,
    pages           integer     NOT NULL DEFAULT 0,
    http_errors     integer     NOT NULL DEFAULT 0,
    items_scraped   integer     NOT NULL DEFAULT 0,
    items_invalid   integer     NOT NULL DEFAULT 0,
    duplicates      integer     NOT NULL DEFAULT 0,
    inserted        integer     NOT NULL DEFAULT 0,
    updated         integer     NOT NULL DEFAULT 0,
    unchanged       integer     NOT NULL DEFAULT 0,
    rows_stored     integer     GENERATED ALWAYS AS (inserted + updated + unchanged) STORED,
    baseline_rows   numeric,
    low_yield       boolean     NOT NULL DEFAULT false,
    alert_sent      boolean     NOT NULL DEFAULT false
);
CREATE INDEX crawl_runs_spider_started ON crawl_runs (spider, started_at DESC);

CREATE TABLE books (
    upc             text PRIMARY KEY,
    title           text          NOT NULL,
    category        text          NOT NULL,
    price           numeric(10,2) NOT NULL CHECK (price > 0),
    price_excl_tax  numeric(10,2) NOT NULL,
    tax             numeric(10,2) NOT NULL,
    currency        char(3)       NOT NULL,
    availability    integer       NOT NULL CHECK (availability >= 0),
    rating          smallint      NOT NULL CHECK (rating BETWEEN 1 AND 5),
    review_count    integer       NOT NULL CHECK (review_count >= 0),
    description     text,
    image_url       text          NOT NULL,
    url             text          NOT NULL,
    content_hash    text          NOT NULL,
    first_seen_at   timestamptz   NOT NULL DEFAULT now(),
    last_seen_at    timestamptz   NOT NULL DEFAULT now(),
    updated_at      timestamptz   NOT NULL DEFAULT now(),
    first_run_id    bigint REFERENCES crawl_runs (id) ON DELETE SET NULL,
    last_run_id     bigint REFERENCES crawl_runs (id) ON DELETE SET NULL
);
CREATE INDEX books_category ON books (category);
CREATE INDEX books_price ON books (price);
CREATE INDEX books_rating ON books (rating);
CREATE INDEX books_title_trgm ON books USING gin (title gin_trgm_ops);

CREATE TABLE authors (
    slug            text PRIMARY KEY,
    name            text        NOT NULL,
    born_date       date,
    born_location   text,
    description     text,
    url             text        NOT NULL,
    content_hash    text        NOT NULL,
    first_seen_at   timestamptz NOT NULL DEFAULT now(),
    last_seen_at    timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    first_run_id    bigint REFERENCES crawl_runs (id) ON DELETE SET NULL,
    last_run_id     bigint REFERENCES crawl_runs (id) ON DELETE SET NULL
);
CREATE INDEX authors_name_trgm ON authors USING gin (name gin_trgm_ops);

CREATE TABLE quotes (
    id              text PRIMARY KEY,           -- fingerprint of normalised text + author
    text            text        NOT NULL,
    author_name     text        NOT NULL,
    author_slug     text        NOT NULL,
    tags            text[]      NOT NULL DEFAULT '{}',
    sources         text[]      NOT NULL DEFAULT '{}',  -- spiders that saw this quote
    url             text        NOT NULL,
    content_hash    text        NOT NULL,
    first_seen_at   timestamptz NOT NULL DEFAULT now(),
    last_seen_at    timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    first_run_id    bigint REFERENCES crawl_runs (id) ON DELETE SET NULL,
    last_run_id     bigint REFERENCES crawl_runs (id) ON DELETE SET NULL
);
CREATE INDEX quotes_author_slug ON quotes (author_slug);
CREATE INDEX quotes_tags ON quotes USING gin (tags);
CREATE INDEX quotes_text_trgm ON quotes USING gin (text gin_trgm_ops);

CREATE TABLE validation_errors (
    id              bigserial PRIMARY KEY,
    run_id          bigint REFERENCES crawl_runs (id) ON DELETE CASCADE,
    spider          text        NOT NULL,
    kind            text        NOT NULL,
    url             text,
    errors          jsonb       NOT NULL,
    raw             jsonb       NOT NULL,
    created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX validation_errors_run ON validation_errors (run_id);

-- The read API connects as a separate role that can only SELECT.
DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'api_reader') THEN
        GRANT USAGE ON SCHEMA public TO api_reader;
        GRANT SELECT ON ALL TABLES IN SCHEMA public TO api_reader;
        ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO api_reader;
    END IF;
END
$$;
