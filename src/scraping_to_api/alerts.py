"""Alert delivery: a JSON POST to any webhook (Alertmanager-style receivers, Slack relays, n8n)."""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from typing import Any

from scraping_to_api import USER_AGENT

log = logging.getLogger(__name__)


def send_webhook(url: str, payload: dict[str, Any], timeout: float = 10.0) -> bool:
    """POST the payload as JSON. Returns True on a 2xx answer; never raises."""
    if not url.startswith(("http://", "https://")):
        log.error("alert webhook URL must be http(s); not sending")
        return False
    body = json.dumps(payload, default=str).encode("utf-8")
    request = urllib.request.Request(  # noqa: S310 - scheme checked above
        url,
        data=body,
        method="POST",
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            ok = bool(200 <= response.status < 300)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        log.error("alert webhook failed: %s", exc)
        return False
    if not ok:  # pragma: no cover - urllib raises HTTPError for non-2xx
        log.error("alert webhook answered %s", response.status)
    return ok
