"""The API image runs several workers; a scrape must see the requests of all of them."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).parent.parent / "src"
OBSERVE = """
from scraping_to_api.api.metrics import REQUEST_LATENCY, render
for _ in range({n}):
    REQUEST_LATENCY.labels("GET", "/v1/books", "200").observe(0.01)
print(render([], []).decode())
"""


def worker(folder: Path, n: int) -> str:
    return subprocess.run(
        [sys.executable, "-c", OBSERVE.format(n=n)],
        env={**os.environ, "PYTHONPATH": str(SRC), "PROMETHEUS_MULTIPROC_DIR": str(folder)},
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def test_latency_histogram_adds_up_all_workers(tmp_path: Path) -> None:
    folder = tmp_path / "metrics"  # created by the first worker
    count = 'api_request_duration_seconds_count{method="GET",route="/v1/books",status="200"}'
    assert f"{count} 4.0" in worker(folder, 4)
    assert f"{count} 13.0" in worker(folder, 9)
