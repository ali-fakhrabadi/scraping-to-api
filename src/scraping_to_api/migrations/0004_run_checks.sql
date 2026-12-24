-- Pages whose parsing raised an exception, and runs accepted as the new usual size.
ALTER TABLE crawl_runs
    ADD COLUMN spider_errors integer NOT NULL DEFAULT 0,
    ADD COLUMN accepted      boolean NOT NULL DEFAULT false;
