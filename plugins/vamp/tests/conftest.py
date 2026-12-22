"""No test starts a real headless Claude run or writes the real run log: a purge test once ran
a real Opus scan on its fixtures and logged it to ~/.busybar/checks.jsonl (2026-12-04)."""

from __future__ import annotations

from pathlib import Path

import pytest

from lib import purgerun, wakecheck


@pytest.fixture(autouse=True)
def _no_real_runs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def refuse(*_: object, **__: object) -> None:
        raise AssertionError("a test started a real headless run; stub it")

    monkeypatch.setattr(wakecheck, "run_once", refuse)
    monkeypatch.setattr(purgerun, "start", refuse)
    monkeypatch.setattr(wakecheck, "CHECKS_LOG", tmp_path / "checks.jsonl")
    monkeypatch.setattr(purgerun, "NEWS_FILE", tmp_path / "news.json")
