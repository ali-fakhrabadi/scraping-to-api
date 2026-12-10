# Contributing

Issues and pull requests are welcome. Please keep changes focused, include tests, and say in
the pull request what you changed and how you checked it.

Security problems: please do not open a public issue. Use **Security → Report a
vulnerability** on GitHub instead.

## Development setup

Start the stack as described in [Quick start](README.md#quick-start). Lint, format check,
type check and the tests with coverage run in the dev image against the stack's PostgreSQL
(the `scraping_test` database):

```bash
DEV_UID=$(id -u) docker compose --profile dev run --rm dev sh scripts/check.sh
```

More in [Development](README.md#development).

## Dependencies

Python dependencies are locked with hashes. Edit the `requirements*.in` files, then regenerate
the locks with `scripts/lock.sh` (the command is in the comment at its top). Use releases that are at least a week old.

## New sources

Please scrape only public data, respect `robots.txt` and rate limits, and add saved fixtures
(`scripts/fetch_fixtures.py`) so the spider tests run offline.
