#!/bin/sh
# Lint, format check, type check and the full test suite with coverage, in the dev image
# against the stack's PostgreSQL (database scraping_test):
#
#   DEV_UID=$(id -u) docker compose --profile dev run --rm dev sh scripts/check.sh
set -eu
ruff check .
ruff format --check .
mypy
python -m pytest -p no:cacheprovider --cov --cov-report=term --cov-fail-under=90 "$@"
