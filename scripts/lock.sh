#!/bin/sh
# Regenerate the hash-pinned lock files inside the Python base image, so they match the
# runtime's Python version and platform:
#
#   docker run --rm -u "$(id -u)" -e HOME=/tmp -v "$PWD:/repo" -w /repo \
#     python:3.12.15-slim-trixie sh scripts/lock.sh
#
# Only releases older than LOCK_EXCLUDE_NEWER are considered (default: 14 days ago), so a
# fresh, possibly compromised upload never lands in a lock file on the day it appears.
set -eu
INDEX="${PIP_INDEX_URL:-https://pypi.org/simple}"
CUTOFF="${LOCK_EXCLUDE_NEWER:-$(date -u -d '14 days ago' +%Y-%m-%dT00:00:00Z)}"
pip install --quiet --index-url "$INDEX" "uv==0.13.7"
export UV_HTTP_TIMEOUT="${UV_HTTP_TIMEOUT:-120}"
compile() {
    python -m uv pip compile "$1" --generate-hashes --python-version 3.12 \
        --python-platform x86_64-unknown-linux-gnu --index-url "$INDEX" \
        --exclude-newer "$CUTOFF" --no-header -o "$2"
}
compile requirements-api.in requirements-api.txt
compile requirements.in requirements.txt
compile requirements-dev.in requirements-dev.txt
echo "lock files updated (releases before $CUTOFF)"
