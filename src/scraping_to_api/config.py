"""Settings from environment variables. Secrets can come from files (``*_FILE``)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from psycopg.conninfo import make_conninfo


def env(name: str, default: str | None = None) -> str | None:
    """Read ``NAME`` or, if ``NAME_FILE`` is set, the stripped content of that file."""
    file_name = os.environ.get(f"{name}_FILE")
    if file_name:
        return Path(file_name).read_text(encoding="utf-8").strip()
    return os.environ.get(name, default)


def env_float(name: str, default: float) -> float:
    value = env(name)
    return default if value in (None, "") else float(value)


def env_int(name: str, default: int) -> int:
    value = env(name)
    return default if value in (None, "") else int(value)


@dataclass(frozen=True)
class DatabaseSettings:
    host: str
    port: int
    name: str
    user: str
    password: str | None

    @classmethod
    def from_env(cls) -> DatabaseSettings:
        return cls(
            host=env("DB_HOST", "localhost") or "localhost",
            port=env_int("DB_PORT", 5432),
            name=env("DB_NAME", "scraping") or "scraping",
            user=env("DB_USER", "scraper") or "scraper",
            password=env("DB_PASSWORD"),
        )

    def conninfo(self, application_name: str = "scraping-to-api") -> str:
        return make_conninfo(
            host=self.host,
            port=self.port,
            dbname=self.name,
            user=self.user,
            password=self.password or None,
            application_name=application_name,
            connect_timeout=10,
        )


@dataclass(frozen=True)
class AlertSettings:
    """When a run counts as "far fewer rows than usual", and where to send the alert."""

    low_yield_ratio: float
    baseline_runs: int
    trend_runs: int
    webhook_url: str | None
    webhook_timeout: float

    @classmethod
    def from_env(cls) -> AlertSettings:
        baseline_runs = env_int("BASELINE_RUNS", 5)
        if baseline_runs < 1:
            raise ValueError(f"BASELINE_RUNS must be at least 1, not {baseline_runs}")
        return cls(
            low_yield_ratio=env_float("LOW_YIELD_RATIO", 0.5),
            baseline_runs=baseline_runs,
            trend_runs=max(env_int("TREND_RUNS", 30), baseline_runs),
            webhook_url=env("ALERT_WEBHOOK_URL") or None,
            webhook_timeout=env_float("ALERT_WEBHOOK_TIMEOUT", 10.0),
        )
