#!/usr/bin/env bash
# Runs once, when the PostgreSQL data volume is first initialised.
#
#   scraper     owns the database and schema: runs migrations
#   crawler     writes crawl results, cannot change or empty tables (20-create-crawler-role.sh)
#   api_reader  the read API: SELECT only (granted by the migrations)
#
# Passwords come from mounted secret files and reach psql through its environment
# (\getenv), never through a command line where `ps` could show them.
set -euo pipefail

read_secret() {
    local file="/run/secrets/$1"
    if [[ ! -s "$file" ]]; then
        echo "missing or empty secret: $file" >&2
        exit 1
    fi
    cat "$file"
}

export SCRAPER_PASSWORD="$(read_secret scraper_db_password)"
export API_READER_PASSWORD="$(read_secret api_db_password)"

psql --no-psqlrc -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
\getenv scraper_password SCRAPER_PASSWORD
\getenv api_password API_READER_PASSWORD
\getenv db POSTGRES_DB

CREATE ROLE scraper WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'scraper_password';
CREATE ROLE api_reader WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'api_password';

ALTER DATABASE :"db" OWNER TO scraper;
REVOKE ALL ON DATABASE :"db" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"db" TO api_reader;
\connect :"db"
ALTER SCHEMA public OWNER TO scraper;
REVOKE ALL ON SCHEMA public FROM PUBLIC;

-- Throwaway database for the integration tests, set up the same way.
CREATE DATABASE scraping_test OWNER scraper;
REVOKE ALL ON DATABASE scraping_test FROM PUBLIC;
GRANT CONNECT ON DATABASE scraping_test TO api_reader;
\connect scraping_test
ALTER SCHEMA public OWNER TO scraper;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
SQL
