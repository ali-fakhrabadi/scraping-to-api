"""Save the HTML fixtures the tests and the offline demo site use.

Fetches a small, fixed set of pages from the two scraping sandboxes (books.toscrape.com and
quotes.toscrape.com), one request at a time with a pause between requests and the project's
User-Agent. The last saved listing page of each crawl has its "next" link removed so the
offline copy is a closed site. Run it rarely: the committed fixtures are the reference.

    python scripts/fetch_fixtures.py [--delay 1.5]
"""

from __future__ import annotations

import argparse
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "sites"
USER_AGENT = "scraping-to-api/0.1 (+https://github.com/ali-fakhrabadi/scraping-to-api)"
NEXT_LINK = re.compile(r'<li class="next">.*?</li>', re.DOTALL)


def fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read()


def target(url: str) -> Path:
    parts = urllib.parse.urlsplit(url)
    path = parts.path
    if path.endswith("/"):
        path += "index.html"
    return ROOT / parts.netloc / path.lstrip("/")


def save(url: str, body: bytes, *, close: bool = False) -> None:
    if close:
        body = NEXT_LINK.sub("", body.decode("utf-8")).encode("utf-8")
    path = target(url)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)
    print(f"saved {url} -> {path.relative_to(ROOT)} ({len(body)} bytes)")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--delay", type=float, default=1.5)
    args = parser.parse_args()

    def get(url: str) -> bytes:
        time.sleep(args.delay)
        return fetch(url)

    books = "https://books.toscrape.com/catalogue/"
    for page in (1, 2):
        url = f"{books}page-{page}.html"
        body = get(url)
        save(url, body, close=page == 2)
        for href in re.findall(rb'<h3><a href="([^"]+)"', body):
            detail = urllib.parse.urljoin(url, href.decode())
            save(detail, get(detail))

    quotes = "https://quotes.toscrape.com"
    authors: set[str] = set()
    for path, last in (("/", False), ("/page/2/", True)):
        body = get(quotes + path)
        save(quotes + path, body, close=last)
        authors.update(h.decode() for h in re.findall(rb'<a href="(/author/[^"]+)"', body))
    for path in sorted(authors):
        save(quotes + path + "/", get(quotes + path))
    for path, last in (("/js/", False), ("/js/page/2/", True)):
        save(quotes + path, get(quotes + path), close=last)
    save(quotes + "/static/jquery.js", get(quotes + "/static/jquery.js"))


if __name__ == "__main__":
    main()
