#!/bin/sh
# Generate local secrets once. Files are git-ignored and mounted as Docker secrets.
set -eu
cd "$(dirname "$0")/.."
mkdir -p secrets
# The directory is private to the owner; the files are world-readable so the non-root users in
# the containers can read their bind-mounted copies. Nobody else on the host can reach them
# through the 0700 directory.
chmod 700 secrets
umask 022
for name in postgres_password scraper_db_password crawler_db_password api_db_password; do
    if [ ! -s "secrets/$name" ]; then
        openssl rand -base64 36 | tr '+/' '-_' | tr -d '=\n' > "secrets/$name"
        echo "created secrets/$name"
    fi
done
chmod 644 secrets/*
