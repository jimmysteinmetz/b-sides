from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from lib import purgerun, wakecheck

START = purgerun.start  # the conftest guard replaces it in every test
NOW = datetime(2026, 1, 9, 15, tzinfo=UTC)


def test_the_goal_is_the_brief_head() -> None:
    assert purgerun.goal({"brief": "Goal: build the toy\nmore"}) == "build the toy"
    assert purgerun.goal({"brief": "Goal met 01-02: shipped"}) == "Goal met 01-02: shipped"
    assert purgerun.goal(None) is None


def test_the_scan_reads_with_searches_and_gives_news_by_item(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    items = [
        {"id": "alpha", "kind": "task", "line": "Move TOY-9", "created": "2026-01-02T10:00:00"},
        {"id": "eps", "kind": "session", "line": "Toy", "brief": "Goal: toy", "tags": ["TOY-7"],
         "open": ["Rename the toy column"],
         "created": "2026-01-01T10:00:00"},
    ]  # fmt: skip
    argvs = []

    def run_once(argv: list[str]) -> dict:
        argvs.append(argv)
        ends = [{"text": "Rename the toy column", "do": "comment on TOY-7"}]
        answer = [
            {"id": "alpha", "status": "finished", "now": "TOY-9 Done 01-04 (Jira)"},
            {"id": "eps", "status": "quiet", "now": "no news", "open": ends},
        ]
        return {"structured_output": {"items": answer}, "total_cost_usd": 1.5}

    monkeypatch.setattr(wakecheck, "run_once", run_once)
    news, said = purgerun.scan(items, NOW)
    assert news["alpha"]["status"] == "finished" and said == "Scanned 2 of 2: 1 with news ($1.50)."
    allowed = argvs[0][argvs[0].index("--allowedTools") + 1].split(",")
    assert "mcp__claude_ai_Gmail__search_threads" in allowed
    assert not any("create" in t or "transition" in t for t in allowed)  # the scan only reads
    assert '"tickets": [\n   "TOY-7"' in argvs[0][2] and '"goal": "toy"' in argvs[0][2]
    assert "Rename the toy column" in argvs[0][2] and purgerun.CAN_DO in argvs[0][2]
    assert "one of\n0, 2, 5, 10, 20, 30, 60, 120, 240, 480. He works" in argvs[0][2]
    saved = json.loads(purgerun.NEWS_FILE.read_text())
    assert saved == {"at": "2026-01-09T15:00:00+00:00", "items": news}
    assert saved["items"]["eps"]["open"][0]["do"] == "comment on TOY-7"
    entry = json.loads(wakecheck.CHECKS_LOG.read_text())
    assert (entry["kind"], entry["cost_usd"]) == ("purge-scan", 1.5)
    assert wakecheck.last_opus() is None  # the scheduled Opus review still runs

    def fail(argv: list[str]) -> dict:
        raise wakecheck.CheckError("budget spent")

    monkeypatch.setattr(wakecheck, "run_once", fail)
    assert purgerun.scan(items, NOW) == ({}, "The scan failed (budget spent); going on without it.")
    assert json.loads(purgerun.NEWS_FILE.read_text()) == saved  # a failed scan keeps the last news


def test_a_background_run_may_change_jira_and_worktrees_but_never_force_or_send(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(purgerun, "RUNS", tmp_path / "runs")
    popened = {}

    def popen(argv: list[str], **kw: object) -> SimpleNamespace:
        popened.update(argv=argv, **kw)
        return SimpleNamespace()

    monkeypatch.setattr(purgerun.subprocess, "Popen", popen)
    item = {"id": "alpha", "line": "ticket?: toy export", "cwd": str(tmp_path / "gone" / "deeper")}
    _, log = START(item, "Topic: Toy work", "TOY")
    argv = popened["argv"]
    assert log == tmp_path / "runs" / "ticket-alpha.json" and popened["cwd"] == tmp_path
    assert popened["stdin"] == subprocess.DEVNULL
    assert "in project TOY" in argv[2] and "Topic: Toy work" in argv[2]
    gone = tmp_path / "gone" / "deeper"
    assert f"Folder: {tmp_path} ({gone} no longer exists, so a worktree" in argv[2]
    assert 'goes in the sprint named "To Refine"' in argv[2] and "atlassianUserInfo" in argv[2]
    assert argv[argv.index("--tools") + 1] == "Bash,ToolSearch"
    allowed = argv[argv.index("--allowedTools") + 1].split(",")
    assert "Bash(git worktree remove:*)" in allowed
    assert not any(word in t for t in allowed for word in ("send", "reply", "commit", "push"))
    denied = argv[argv.index("--disallowedTools") + 1].split(",")
    assert "Bash(git worktree remove *--force*)" in denied
    START({**item, "id": "beta"}, "", None)
    assert "Do this task now" in popened["argv"][2]
    assert (tmp_path / "runs" / "do-beta.json").exists()


def test_finish_reads_the_answer_and_says_why_a_run_failed(tmp_path: Path) -> None:
    log = tmp_path / "do-alpha.json"
    log.with_suffix(".err").write_text("")
    proc = SimpleNamespace(wait=lambda timeout: 0)
    said = {"done": True, "said": "TOY-12 created", "created": ["https://jira.example/TOY-12"]}
    log.write_text(json.dumps({"structured_output": said, "total_cost_usd": 0.2}))
    assert purgerun.finish(proc, log, NOW) == said
    log.write_text(json.dumps({"is_error": True, "result": "budget spent"}))
    failed = purgerun.finish(proc, log, NOW)
    assert failed == {"done": False, "said": "the run failed: budget spent", "created": []}

    def hang(timeout: int) -> None:
        raise subprocess.TimeoutExpired("claude", timeout)

    killed = []
    slow = SimpleNamespace(wait=hang, kill=lambda: killed.append(1))
    assert purgerun.finish(slow, log, NOW)["said"] == "timed out after 15 minutes" and killed
    kinds = [json.loads(line)["kind"] for line in wakecheck.CHECKS_LOG.read_text().splitlines()]
    assert kinds == ["do-alpha"] * 3


def test_a_worktree_task_runs_in_its_main_repo(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q", str(repo)], check=True)
    subprocess.run([*git, "-C", str(repo), "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    subprocess.run([*git, "-C", str(repo), "worktree", "add", "-q", "../wt"], check=True)
    wt = tmp_path / "wt"
    assert purgerun.run_dir(wt) == (
        repo.resolve(),
        f"{repo.resolve()} (the main repo of the worktree {wt})",
    )
    assert purgerun.run_dir(repo) == (repo, str(repo))
    assert purgerun.run_dir(tmp_path) == (tmp_path, str(tmp_path))  # not a repo
