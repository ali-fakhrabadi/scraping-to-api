# syntax=docker/dockerfile:1
# Three targets:
#   api      slim Python image with only the read API's dependencies
#   crawler  Playwright base image (Chromium included) for spiders, scheduler and migrations
#   dev      the crawler's packages + test and lint tools
# Base images are pinned by digest; Python packages come from hash-checked lock files.

ARG PYTHON_IMAGE=python:3.12.15-slim-trixie@sha256:a0f57064cbdcd6285fa45f51237ab0b35ea8ebaed06a1f5973e89e19dfb86704
ARG PLAYWRIGHT_IMAGE=mcr.microsoft.com/playwright/python:v1.64.1-noble@sha256:330d401ae23c905896a0c26c66c36fc971b621519e7b11b435a8328d7bf6e031

FROM ${PYTHON_IMAGE} AS api
ARG PIP_INDEX_URL=https://pypi.org/simple
# The metrics directory lets the uvicorn workers report one shared latency histogram.
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app/src \
    PROMETHEUS_MULTIPROC_DIR=/tmp/prometheus-metrics
RUN apt-get update && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin api
COPY requirements-api.txt /tmp/requirements-api.txt
RUN pip install --no-cache-dir --require-hashes --index-url "$PIP_INDEX_URL" \
      -r /tmp/requirements-api.txt && rm /tmp/requirements-api.txt
COPY src /app/src
WORKDIR /app
USER api
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --retries=5 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"]
CMD ["uvicorn", "scraping_to_api.api.app:app", "--host", "0.0.0.0", "--port", "8000", \
     "--workers", "2", "--no-server-header", "--no-access-log"]

FROM ${PLAYWRIGHT_IMAGE} AS crawler-deps
ARG PIP_INDEX_URL=https://pypi.org/simple
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app/src \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN apt-get update && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --break-system-packages --require-hashes \
      --index-url "$PIP_INDEX_URL" -r /tmp/requirements.txt && rm /tmp/requirements.txt

FROM crawler-deps AS crawler
# The base image ships pip and virtualenv, and a cached pip wheel. Crawls need none of them, and
# pip bundles old copies of certifi, urllib3 and msgpack that nothing here can update.
RUN pip uninstall --yes --break-system-packages virtualenv pip \
    && rm -rf /root/.cache/virtualenv
COPY scrapy.cfg /app/scrapy.cfg
COPY src /app/src
WORKDIR /app
USER pwuser
CMD ["python3", "-m", "scraping_to_api", "schedule"]

FROM crawler-deps AS dev
ARG PIP_INDEX_URL=https://pypi.org/simple
COPY requirements-dev.txt /tmp/requirements-dev.txt
RUN pip install --no-cache-dir --break-system-packages --require-hashes \
      --index-url "$PIP_INDEX_URL" -r /tmp/requirements-dev.txt && rm /tmp/requirements-dev.txt
ENV PYTHONPATH=/repo/src
WORKDIR /repo
USER pwuser
