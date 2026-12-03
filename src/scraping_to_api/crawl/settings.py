"""Scrapy settings. The defaults are deliberately polite: one request at a time per site,
at least CRAWL_DELAY seconds apart (AutoThrottle slows down further when the site does),
robots.txt obeyed, and a User-Agent that says who is crawling and where to read about it."""

from __future__ import annotations

import os

from scraping_to_api import USER_AGENT as DEFAULT_USER_AGENT

BOT_NAME = "scraping_to_api"
SPIDER_MODULES = ["scraping_to_api.spiders"]
NEWSPIDER_MODULE = "scraping_to_api.spiders"

USER_AGENT = os.environ.get("CRAWL_USER_AGENT") or DEFAULT_USER_AGENT
ROBOTSTXT_OBEY = True

CONCURRENT_REQUESTS = 4
CONCURRENT_REQUESTS_PER_DOMAIN = 1
DOWNLOAD_DELAY = float(os.environ.get("CRAWL_DELAY", "1.0"))
DOWNLOAD_DELAY_JITTER = 0  # a steady, predictable pace
AUTOTHROTTLE_ENABLED = True
AUTOTHROTTLE_START_DELAY = DOWNLOAD_DELAY
AUTOTHROTTLE_MAX_DELAY = 30.0
AUTOTHROTTLE_TARGET_CONCURRENCY = 1.0
DOWNLOAD_TIMEOUT = 30
RETRY_ENABLED = True
RETRY_TIMES = 3
RETRY_HTTP_CODES = [429, 500, 502, 503, 504, 522, 524, 408]
COOKIES_ENABLED = False
TELNETCONSOLE_ENABLED = False
HTTPCACHE_ENABLED = False

TWISTED_REACTOR = "twisted.internet.asyncioreactor.AsyncioSelectorReactor"
REQUEST_FINGERPRINTER_IMPLEMENTATION = "2.7"
FEED_EXPORT_ENCODING = "utf-8"
LOG_LEVEL = os.environ.get("CRAWL_LOG_LEVEL", "INFO")

ITEM_PIPELINES = {
    "scraping_to_api.crawl.pipelines.ValidationPipeline": 100,
    "scraping_to_api.crawl.pipelines.DeduplicationPipeline": 200,
    "scraping_to_api.crawl.pipelines.PostgresPipeline": 300,
}
EXTENSIONS = {
    "scraping_to_api.crawl.runs.RunRecorder": 100,
}
