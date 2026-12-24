from __future__ import annotations

import json
import subprocess
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from scraping_to_api import cli, scheduler
from scraping_to_api.config import AlertSettings, DatabaseSettings, env


def test_parse_schedule() -> None:
    jobs = scheduler.parse_schedule("books=0 3 * * *;  quotes_js=*/30 * * * * ;")
    assert jobs == [scheduler.Job("books", "0 3 * * *"), scheduler.Job("quotes_js", "*/30 * * * *")]
    assert len(scheduler.parse_schedule(scheduler.DEFAULT_SCHEDULE)) == 3


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "empty"),
        ("books", "spider=<cron>"),
        ("films=0 3 * * *", "unknown spider"),
        ("books=61 3 * * *", "61"),
    ],
)
def test_parse_schedule_rejects(text: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        scheduler.parse_schedule(text)


def test_build_scheduler_registers_jobs(tmp_path: Path) -> None:
    jobs = scheduler.parse_schedule("books=0 3 * * *; quotes=20 3 * * *")
    sched = scheduler.build_scheduler(jobs, 60, tmp_path / "hb")
    ids = sorted(job.id for job in sched.get_jobs())
    assert ids == ["crawl-books", "crawl-quotes", "heartbeat"]
    crawl_job = sched.get_job("crawl-books")
    assert crawl_job.max_instances == 1 and crawl_job.coalesce is True
    scheduler.heartbeat(tmp_path / "hb")
    assert int((tmp_path / "hb").read_text()) > 0


def test_start_up_crawls_do_not_hold_up_the_heartbeat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started, release, beat = threading.Event(), threading.Event(), threading.Event()
    crawled: list[str] = []

    def slow_crawl(spider: str, timeout: int) -> int:
        crawled.append(spider)
        started.set()
        release.wait(20)
        return 0

    monkeypatch.setattr(scheduler, "run_crawl", slow_crawl)
    monkeypatch.setattr(scheduler, "heartbeat", lambda _path: beat.set())
    jobs = scheduler.parse_schedule("books=0 3 * * *")
    sched = scheduler.build_scheduler(jobs, 60, tmp_path / "hb", ["books", "quotes"])
    thread = threading.Thread(target=sched.start, daemon=True)
    thread.start()
    try:
        assert started.wait(10)
        sched.modify_job("heartbeat", next_run_time=datetime.now(UTC))
        assert beat.wait(10), "no heartbeat while a start-up crawl was running"
        assert crawled == ["books"]  # one after the other
    finally:
        release.set()
        sched.shutdown(wait=True)
        thread.join(10)
    assert crawled == ["books", "quotes"]


def test_run_crawl_reports_exit_code(monkeypatch: pytest.MonkeyPatch, caplog: Any) -> None:
    calls: list[list[str]] = []

    def fake_run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 2)

    monkeypatch.setattr(subprocess, "run", fake_run)
    caplog.set_level("INFO")
    assert scheduler.run_crawl("books", 60) == 2
    assert calls[0][-3:] == ["scraping_to_api", "crawl", "books"]
    assert "low yield (alert raised)" in caplog.text


def test_run_crawl_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    def slow(argv: list[str], **kwargs: Any) -> None:
        raise subprocess.TimeoutExpired(argv, 1)

    monkeypatch.setattr(subprocess, "run", slow)
    assert scheduler.run_crawl("books", 1) == 1


def test_settings_from_env_and_secret_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = tmp_path / "pw"
    secret.write_text("s3cret\n", encoding="utf-8")
    monkeypatch.setenv("DB_PASSWORD_FILE", str(secret))
    monkeypatch.setenv("DB_HOST", "db.internal")
    monkeypatch.setenv("LOW_YIELD_RATIO", "0.3")
    monkeypatch.setenv("ALERT_WEBHOOK_URL", "")
    assert env("DB_PASSWORD") == "s3cret"
    db = DatabaseSettings.from_env()
    assert (db.host, db.password) == ("db.internal", "s3cret")
    assert "password=s3cret" in db.conninfo()
    alerts = AlertSettings.from_env()
    assert (alerts.low_yield_ratio, alerts.webhook_url) == (0.3, None)


def test_cli_openapi_export(tmp_path: Path) -> None:
    out = tmp_path / "openapi.json"
    assert cli.main(["openapi", str(out)]) == 0
    schema = json.loads(out.read_text(encoding="utf-8"))
    assert schema["info"]["title"] == "Scraping-to-API"
    assert {"/v1/books", "/v1/quotes", "/v1/runs", "/metrics"} <= set(schema["paths"])


@pytest.mark.db
def test_cli_migrate_is_idempotent(migrated: None, capsys: Any) -> None:
    assert cli.main(["migrate"]) == 0
    assert "none pending" in capsys.readouterr().out


def test_parse_run_on_start() -> None:
    assert scheduler.parse_run_on_start(" books, quotes_js ,") == ["books", "quotes_js"]
    assert scheduler.parse_run_on_start("") == []
    with pytest.raises(ValueError, match="unknown spider 'film' in RUN_ON_START"):
        scheduler.parse_run_on_start("books, film")


def test_crawl_refuses_invalid_alert_settings(monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    monkeypatch.setenv("LOW_YIELD_RATIO", "half")
    assert cli.main(["crawl", "books"]) == 1
    assert "invalid alert settings" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [["crawl", "films"], ["crawl"], ["nonsense"], []])
def test_wrong_command_line_does_not_look_like_low_yield(argv: list[str], capsys: Any) -> None:
    with pytest.raises(SystemExit) as stopped:
        cli.main(argv)
    assert stopped.value.code == 1  # 2 means "low yield"
    assert "error:" in capsys.readouterr().err


def test_run_windows_are_checked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BASELINE_RUNS", "8")
    monkeypatch.setenv("TREND_RUNS", "3")
    assert AlertSettings.from_env().trend_runs == 8  # never shorter than the baseline
    monkeypatch.setenv("BASELINE_RUNS", "0")
    with pytest.raises(ValueError, match="BASELINE_RUNS must be at least 1"):
        AlertSettings.from_env()


@pytest.mark.db
def test_cli_accept(db: Any, capsys: Any) -> None:
    assert cli.main(["accept", "books"]) == 1
    assert "no finished run" in capsys.readouterr().err
    db.execute(
        "INSERT INTO crawl_runs (spider, status, inserted, low_yield)"
        " VALUES ('books', 'finished', 300, true)"
    )
    assert cli.main(["accept", "books"]) == 0
    assert "300 rows are now the usual size for books" in capsys.readouterr().out
    assert db.execute("SELECT low_yield, accepted FROM crawl_runs").fetchone() == (True, True)
