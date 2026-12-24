#!/usr/bin/env bash
# Creates the role the crawls connect as. Its table privileges come from migration 0002.
#
#   crawler     SELECT, INSERT, UPDATE: a compromised crawler cannot drop, empty or alter tables
#
# Runs by itself on a new data volume. For a database that already exists, run it once by hand
# before the first `migrate` with migration 0002 (see "Upgrading" in the README). Running it
# again only sets the password again.
set -euo pipefail

secret_file=/run/secrets/crawler_db_password
if [[ ! -s "$secret_file" ]]; then
    echo "missing or empty secret: $secret_file" >&2
    exit 1
fi
export CRAWLER_PASSWORD="$(cat "$secret_file")"

psql --no-psqlrc -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
\getenv crawler_password CRAWLER_PASSWORD
\getenv db POSTGRES_DB

SELECT 'CREATE ROLE crawler' WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'crawler') \gexec
ALTER ROLE crawler WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'crawler_password';
GRANT CONNECT ON DATABASE :"db" TO crawler;
GRANT CONNECT ON DATABASE scraping_test TO crawler;
SQL
