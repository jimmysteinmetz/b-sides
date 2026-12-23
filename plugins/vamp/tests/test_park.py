"""Tests for the park list. All names and data are invented."""

from __future__ import annotations

import json
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import click
import pytest
from click.testing import CliRunner

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib import handoff, park
from tools import park as park_cli

NOW = datetime(2026, 1, 5, 17, 0, tzinfo=UTC)
SID = "toy-session"
BLOCK = "-- handoff --\nGoal: {goal}\nNeeds you: {needs}"


def _assistant(*blocks: dict, sidechain: bool = False, cwd: str = "/work/clients/acme/toy") -> dict:
    return {
        "type": "assistant",
        "isSidechain": sidechain,
        "cwd": cwd,
        "timestamp": "2026-01-05T16:00:00Z",
        "message": {"role": "assistant", "content": list(blocks)},
    }


def _tool(name: str, **args: object) -> dict:
    return {"type": "tool_use", "id": name, "name": name, "input": args}


def _text(goal: str, needs: str = "review only") -> dict:
    return {"type": "text", "text": "Done.\n\n" + BLOCK.format(goal=goal, needs=needs)}


@pytest.fixture
def transcript(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(handoff, "CLIENTS_DIR", Path("/work/clients"))
    entries = [
        _assistant(_text("build the toy pipeline")),
        _assistant(
            _tool("Write", file_path="/work/clients/acme/toy/definitions/main.sqlx"),
            _tool("Edit", file_path="/work/clients/acme/toy/run.py"),
            _tool("Edit", file_path="/work/clients/acme/toy/run.py"),
            _tool("Read", file_path="/work/clients/acme/toy/README.md"),
            _tool("Bash", command="cd /work/clients/acme/toy && git commit -m 'feat: toy'\nmore"),
            _tool("Bash", command="ls -la"),
        ),
        _assistant(
            _tool("mcp__claude_ai_Atlassian_MCP__getJiraIssue", issueIdOrKey="TOY-1"),
            _tool(
                "mcp__claude_ai_Atlassian_MCP__addOrEditJiraIssueComment",
                issueIdOrKey="TOY-2",
                commentBody="mentions TOY-1 too",
            ),
            _tool(
                "mcp__claude_ai_Gmail__create_draft",
                to=["robin@toy.example"],
                subject="Toy credentials",
                body="secret body text",
            ),
        ),
        _assistant(_tool("Write", file_path="/elsewhere/agent-scratch.md"), sidechain=True),
        _assistant(_text("build the toy pipeline", "approve the PR")),
        _assistant(_text("hand the toy over")),
    ]
    path = tmp_path / "projects" / "-work-toy" / f"{SID}.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text("\n".join(json.dumps(e) for e in entries))
    return tmp_path


def test_facts_keep_what_a_session_wrote_apart_from_what_it_read(transcript: Path) -> None:
    found = park.facts(SID, transcript)
    assert found["client"] == found["project"] == "acme"
    assert found["goals"] == ["build the toy pipeline", "hand the toy over"]
    assert found["needs"] == "review only"
    assert found["wrote"] == [
        "/work/clients/acme/toy/definitions/main.sqlx",
        "/work/clients/acme/toy/run.py",
    ]  # once each; the README was only read, the sidechain's scratch file is not the session's
    assert found["shipped"] == ["git commit -m 'feat: toy'"]
    assert found["jira_changed"] == ["TOY-2", "TOY-1"]  # the comment touched both keys
    assert found["jira_read"] == []
    draft = found["changed"][-1]
    assert draft == {
        "tool": "create_draft",
        "to": "['robin@toy.example']",
        "subject": "Toy credentials",
    }
    assert found["tags"] == ["acme", "TOY-2", "TOY-1", "wrote:py", "wrote:sqlx", "robin"]


def test_facts_for_an_unknown_session(tmp_path: Path) -> None:
    with pytest.raises(park.ParkError, match="no transcript"):
        park.facts("nobody", tmp_path)


SESSION = {
    "title": "Toy pipeline",
    "line": "toy pipeline, waiting on Robin for credentials",
    "tier": "week",
    "wake": "Robin replies with the credentials",
    "threads": ["gmail:abc123"],
    "brief": "Goal: ship the toy pipeline. Old session: toy-session",
    "tags": ["Globex", "#toy"],
}


@pytest.mark.parametrize(
    ("payload", "error"),
    [
        ({"session": None, "tasks": []}, "nothing to park"),
        ({"tasks": [{"line": "x", "tier": "urgent"}]}, "tier must be one of"),
        ({"tasks": [{"line": "x", "tier": "soon"}]}, "needs the fact"),
        ({"tasks": [{"line": "x", "tier": "week", "due": "Friday"}]}, "YYYY-MM-DD"),
        ({"tasks": [{"line": " ", "tier": "week"}]}, "line is empty"),
        ({"session": SESSION, "tasks": [{"line": "x", "tier": "week"}]}, "own words"),
        ({"session": {**SESSION, "brief": ""}}, "restart brief"),
        ({"session": {**SESSION, "title": " "}}, "needs a title"),
        ({"session": {**SESSION, "title": "x" * 41}}, "needs a title"),
    ],
)
def test_record_refuses_an_incomplete_record(
    transcript: Path, tmp_path: Path, payload: dict, error: str
) -> None:
    with pytest.raises(park.ParkError, match=error):
        park.record(payload, park.facts(SID, transcript), NOW, tmp_path / "park")
    assert not (tmp_path / "park").exists()


def test_record_writes_items_and_reparking_replaces_the_session(
    transcript: Path, tmp_path: Path
) -> None:
    folder, found = tmp_path / "park", park.facts(SID, transcript)
    task = {
        "line": "rename the toy column",
        "tier": "soon",
        "fact": "Casey asked",
        "due": "2026-01-09",
        "asked": "I'll pick the rename up later",
    }
    loose = {**SESSION, "open": ["Tidy the toy notes", " "]}
    first = park.record({"session": loose, "tasks": [task]}, found, NOW, folder)
    parked, moved = first
    assert parked["open"] == ["Tidy the toy notes"] and moved["asked"] == task["asked"]
    assert parked["kind"] == "session" and parked["session"] == SID
    assert parked["tags"][-2:] == ["#globex", "#toy"]
    assert parked["artifacts"]["jira_changed"] == ["TOY-2", "TOY-1"]
    assert parked["last_active"] == "2026-01-05T16:00:00Z"
    assert moved["kind"] == "task" and moved["tags"] == ["acme"] and moved["fact"] == "Casey asked"
    assert moved["title"] == "Toy pipeline"

    again = {**SESSION, "line": "toy pipeline, credentials arrived"}
    kept = {"place": 3, "today": {"on": "2026-01-05", "as": "highlight"}}  # set on the page
    park.save(parked | kept, folder)
    (reparked,) = park.record({"session": again, "tasks": []}, found, NOW, folder)
    assert kept.items() <= reparked.items() and "place" not in moved
    items = park.load(folder)
    assert [i["open"] for i in items if i["kind"] == "session"] == [[]]  # replaced, not added to
    assert {i["line"] for i in items} == {
        "toy pipeline, credentials arrived",
        "rename the toy column",
    }


def test_load_skips_a_broken_file(tmp_path: Path) -> None:
    (tmp_path / "bad.json").write_text("{")
    assert park.load(tmp_path) == []


def test_project_goals_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "goals.json"
    assert park.goal("acme", path) is None
    park.set_goal("acme", " Ship the toy platform by spring. ", path)
    park.set_goal("other", "Keep the lights on.", path)
    assert park.goal("acme", path) == "Ship the toy platform by spring."


def test_a_board_is_a_key_from_a_link_or_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(park, "BOARDS_FILE", tmp_path / "boards.json")
    monkeypatch.setattr(park, "SITES_FILE", tmp_path / "sites.json")
    site = "https://jira.example"
    for text, key in {
        f"{site}/jira/software/c/projects/TOY/boards/12": "TOY",
        f"{site}/browse/TOY-9": "TOY",
        f"{site}/secure/RapidBoard.jspa?rapidView=3&projectKey=TOY": "TOY",
        " toy ": "TOY",
        "None": "none",
        f"{site}/dashboards/1": None,
    }.items():
        assert park.board_key(text) == key, text
    assert park.board("acme") is None and park.board(None) is None
    run = CliRunner().invoke
    assert "not saved yet" in run(park_cli.cli, ["board", "acme"]).output
    assert "acme: TOY" in run(park_cli.cli, ["board", "acme", f"{site}/browse/TOY-9"]).output
    assert "no board" in run(park_cli.cli, ["board", "tools", "none"]).output
    assert (park.board("acme"), park.board("tools")) == ("TOY", "none")
    assert json.loads(park.SITES_FILE.read_text()) == {"TOY": site}  # so its tickets can be links
    run(park_cli.cli, ["board", "acme", "TOY"])  # a bare key names no site, and forgets none
    assert json.loads(park.SITES_FILE.read_text()) == {"TOY": site}
    assert run(park_cli.cli, ["board", "acme", f"{site}/dashboards/1"]).exit_code == 1


def test_cli_needs_a_session(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    result = CliRunner().invoke(park_cli.cli, ["facts"])
    assert result.exit_code == 1
    assert "No session" in result.output


def test_cli_record_reads_stdin_and_reports_each_item(
    transcript: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    facts, record = park.facts, park.record
    monkeypatch.setattr(park, "facts", lambda sid: facts(sid, transcript))
    monkeypatch.setattr(park, "record", lambda p, f, now: record(p, f, now, tmp_path / "park"))
    payload = json.dumps({"session": SESSION, "tasks": []})
    result = CliRunner().invoke(park_cli.cli, ["record", "--session", SID], input=payload)
    assert result.exit_code == 0, result.output
    assert result.output.startswith("Parked session ")
    bad = CliRunner().invoke(park_cli.cli, ["record", "--session", SID], input="[]")
    assert bad.exit_code == 1 and "must be an object" in bad.output
    # A headless park passes the record as an argument, apostrophes escaped as \u0027.
    task = '{"line": "Check Casey\\u0027s note", "tier": "week", "asked": "later"}'
    arg = f'{{"session": null, "tasks": [{task}]}}'
    result = CliRunner().invoke(park_cli.cli, ["record", "--session", SID, arg])
    assert result.exit_code == 0 and "Check Casey's note" in result.output, result.output


def test_record_holds_a_line_to_a_title(transcript: Path, tmp_path: Path) -> None:
    found, folder = park.facts(SID, transcript), tmp_path / "park"
    long = {"line": "x" * 81, "tier": "week", "asked": "later"}
    with pytest.raises(park.ParkError, match="move the rest to detail"):
        park.record({"tasks": [long]}, found, NOW, folder)
    with pytest.raises(park.ParkError, match="move the rest to the brief"):
        park.record({"session": {**SESSION, "line": "x" * 81}}, found, NOW, folder)
    task = {"line": "rename the toy column", "tier": "week", "detail": " see PR 7 ", "asked": "y"}
    (written,) = park.record({"tasks": [task]}, found, NOW, folder)
    assert written["detail"] == "see PR 7"


def test_cli_list_groups_by_session_and_show_prints_one(
    transcript: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder, found = tmp_path / "park", park.facts(SID, transcript)
    tasks = [
        {"line": "tidy the toy notes", "tier": "someday", "tags": ["toy"], "asked": "y"},
        {"line": "rename the toy column", "tier": "soon", "fact": "Casey asked", "asked": "y"},
    ]
    parked, *_ = park.record({"session": SESSION, "tasks": tasks}, found, NOW, folder)
    load = park.load
    monkeypatch.setattr(park, "load", lambda *_: load(folder))
    monkeypatch.setenv("COLUMNS", "100")
    related = {**SESSION, "line": "toy dashboard, waiting on Ana"}
    (other,) = park.record({"session": related}, {**found, "session": "toy-two"}, NOW, folder)
    lines = CliRunner().invoke(park_cli.cli, ["list"]).output.splitlines()
    col = park_cli.NAME_COL
    assert lines[0] == "Toy pipeline"
    assert lines[1].startswith(f"  {parked['id']:<{col - 2}}week    toy pipeline, waiting on")
    assert "#globex #toy" in lines[1] and "#toy" not in lines[2] + lines[3]
    assert lines[2][col:].startswith("soon    rename") and lines[3][col:].startswith("someday tidy")
    assert lines[4].startswith(f"  {other['id']}") and "toy dashboard" in lines[4]
    assert all(len(line) <= 100 for line in lines)
    assert lines[-3].startswith("2 sessions, 2 tasks: 1 soon, 2 week, 1 someday")
    park.done(parked, NOW, folder)
    lines = CliRunner().invoke(park_cli.cli, ["list"]).output.splitlines()
    assert lines[0] == "Toy pipeline"  # the done session's tasks stay under its title
    assert lines[1].startswith("  ") and lines[1][col:].startswith("soon    rename")
    assert lines[3].startswith(f"  {other['id']}")
    shown = CliRunner().invoke(park_cli.cli, ["show", other["id"]]).output
    assert "Title:   Toy pipeline" in shown
    assert "Wake:    Robin replies with the credentials" in shown
    assert f"vamp resume {other['id']}" in shown and shown.rstrip().endswith(
        "Old session: toy-session"
    )
    assert CliRunner().invoke(park_cli.cli, ["show", "zzzz"]).exit_code == 1


def test_items_get_names_and_a_reparked_session_keeps_its_own(
    transcript: Path, tmp_path: Path
) -> None:
    folder, found = tmp_path / "park", park.facts(SID, transcript)
    assert len(set(park.NAMES)) == len(park.NAMES) > 90 and all(
        n.isalpha() and n.islower() for n in park.NAMES
    )
    first = park.record(
        {"session": SESSION, "tasks": [{"line": "a", "tier": "week", "asked": "y"}]},
        found,
        NOW,
        folder,
    )
    assert all(i["id"] in park.NAMES for i in first) and first[0]["id"] != first[1]["id"]
    again = park.record({"session": SESSION, "tasks": []}, found, NOW, folder)
    assert again[0]["id"] == first[0]["id"]
    assert park._name(set(park.NAMES)).endswith("2")


def test_find_and_done(transcript: Path, tmp_path: Path) -> None:
    folder = tmp_path / "park"
    folder.mkdir()
    for name in ("crab", "crane"):
        (folder / f"{name}.json").write_text(json.dumps({"id": name, "created": "x"}))
    assert park.find("crab", folder)["id"] == "crab"
    assert park.find("cran", folder)["id"] == "crane"
    assert park.find("cra", folder) is None and park.find("owl", folder) is None
    park.done(park.find("crab", folder), NOW, folder)
    assert [i["id"] for i in park.load(folder)] == ["crane"]
    assert (folder / "done" / "20260105170000-crab.json").exists()


def test_archive_frees_the_name_until_unarchived(
    transcript: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder, found, log = tmp_path / "park", park.facts(SID, transcript), tmp_path / "wakes.jsonl"
    words = {"crab", "owl", "yak"}
    monkeypatch.setattr(park, "NAMES", tuple(sorted(words)))
    session, task = park.record(
        {
            "session": SESSION,
            "tasks": [{"line": "rename the toy column", "tier": "week", "asked": "y"}],
        },
        found,
        NOW,
        folder,
    )
    woke = {"at": NOW.isoformat(), "trigger": "reply", "why": "Robin replied"}
    # Filed under the one word in use neither on the list nor in the archive.
    shelf = park.archive({**task, "woke": woke, "purges": 2}, NOW, folder, log)
    assert shelf == (words - {session["id"], task["id"]}).pop()
    assert park.archive(session, NOW, folder, log) == task["id"]
    assert park.load(folder) == []
    shelved = {i["id"]: i for i in park.load(folder / park.ARCHIVE)}
    assert shelved[shelf]["line"] == "rename the toy column" and "woke" not in shelved[shelf]
    assert shelved[shelf]["archived"] == NOW.isoformat()
    assert json.loads(log.read_text())["outcome"] == "archived"
    assert park.parked_session(SID, [], folder)["line"] == session["line"]  # heads its tasks
    # Every name is back in the pool.
    three = [{"line": f"toy {n}", "tier": "week", "asked": "y"} for n in range(3)]
    assert {i["id"] for i in park.record({"tasks": three}, found, NOW, folder)} == words
    monkeypatch.setattr(park, "FOLDER", folder)
    listed = CliRunner().invoke(park_cli.cli, ["archived"]).output
    assert "Toy pipeline" in listed and shelf in listed and "vamp unarchive" in listed
    assert CliRunner().invoke(park_cli.cli, ["unarchive", "zzzz"]).exit_code == 1
    # The list has its word now, so it comes back under another.
    back = CliRunner().invoke(park_cli.cli, ["unarchive", shelf]).output
    restored = next(i for i in park.load(folder) if i["line"] == "rename the toy column")
    assert restored["id"].endswith("2") and back.startswith(f"Back on the list as {restored['id']}")
    assert restored["purges"] == 0 and "archived" not in restored
    # Parking the archived session again replaces it, as it would on the list.
    park.record({"session": SESSION}, found, NOW, folder)
    assert CliRunner().invoke(park_cli.cli, ["archived"]).output == "Nothing is archived.\n"
    assert sum(i["kind"] == "session" for i in park.load(folder)) == 1


def test_launch_resumes_a_session_or_starts_fresh_from_what_was_parked(
    transcript: Path, tmp_path: Path
) -> None:
    session = {"kind": "session", "session": SID, "cwd": str(tmp_path), "brief": "Goal: toy."}
    assert park_cli.launch(session, False, False, transcript) == (
        tmp_path,
        ["claude", "--resume", SID],
        None,
    )
    assert park_cli.launch(session, True, False, transcript)[1][-1] == "--fork-session"
    cwd, argv, why = park_cli.launch({**session, "session": "gone"}, False, False, transcript)
    assert argv[1].endswith("Goal: toy.") and why == "the session's history has expired"
    cwd, argv, why = park_cli.launch(
        {**session, "cwd": str(tmp_path / "old-worktree")}, False, False, transcript
    )
    assert cwd == tmp_path and why.endswith("is gone")
    task = {**session, "kind": "task", "line": "rename the toy column", "detail": "see PR 7"}
    cwd, argv, why = park_cli.launch(task, False, False, transcript)
    assert argv[1].startswith(
        "A task parked from an earlier session: rename the toy column\nsee PR 7"
    )
    assert why is None


def test_headless_park_runs_an_unsaved_copy_with_only_the_park_tools(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(park, "SKILL", tmp_path / "SKILL.md")
    park.SKILL.write_text("---\nname: park\n---\n\n# Park\n\nTags: $ARGUMENTS\n")
    argv = park.headless("s-toy", ["#globex"])
    assert argv[:3] == ["claude", "-p", "\n# Park\n\nTags: #globex\n"]
    flag = {f: argv[argv.index(f) + 1] for f in ("--resume", "--tools", "--permission-mode")}
    assert flag == {
        "--resume": "s-toy",
        "--tools": "Bash,Read,Grep,Glob",
        "--permission-mode": "dontAsk",
    }
    assert {"--fork-session", "--no-session-persistence", "--restricted"} <= set(argv)
    allowed = argv[argv.index("--allowedTools") + 1].split(",")
    assert allowed == list(park.HEADLESS_TOOLS)
    assert not [t for t in allowed if t.startswith("Bash(") and not t.startswith("Bash(vamp ")]
    assert "--session s-toy" in argv[argv.index("--append-system-prompt") + 1]
    assert park.headless("s-toy", [])[2].endswith("Tags: none\n")


def test_written_finds_what_a_park_wrote_since_it_started(tmp_path: Path) -> None:
    def put(name: str, kind: str, session: str, created: str) -> None:
        item = {"id": name, "kind": kind, "session": session, "created": created}
        (tmp_path / f"{name}.json").write_text(json.dumps(item))

    put("cupps", "task", "s1", "2026-01-05T17:05:00+00:00")
    put("zeller", "session", "s1", "2026-01-05T17:05:00+00:00")
    put("oladipo", "task", "s1", "2026-01-04T09:00:00+00:00")  # an earlier park's task
    put("watford", "task", "s2", "2026-01-05T17:06:00+00:00")  # another session's
    assert [i["id"] for i in park.written("s1", NOW, tmp_path)] == ["zeller", "cupps"]
    assert park.written("s3", NOW, tmp_path) == []


def _user(text: str) -> dict:
    return {"type": "user", "timestamp": "2026-01-05T15:00:00Z", "message": {"content": text}}


def _transcript_file(root: Path, sid: str, *entries: dict) -> None:
    path = root / "projects" / "-work-toy" / f"{sid}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(e) for e in entries))


def test_scan_reads_title_goals_and_what_was_written() -> None:
    entries = [
        {"type": "ai-title", "aiTitle": "Toy guess"},
        {"type": "custom-title", "customTitle": "Toy pipeline"},
        _assistant(_text("build the toy pipeline")),
        _assistant(
            _tool("Write", file_path="/w/main.sqlx", content="CREATE TABLE toy_orders"),
            _tool("Bash", command="cat > notes.md <<'X'\nfrobnitz\nX"),
            _tool("Bash", command="bq query 'select * from toy_readonly where n > 5'"),
            _tool("mcp__claude_ai_Gmail__send_message", subject="Gizmo plan"),
            _tool("mcp__claude_ai_Gmail__get_thread", threadId="quux"),
        ),
        _assistant(_tool("Write", file_path="/w/side.md", content="sidequest"), sidechain=True),
        _user("thanks"),
    ]
    found = park.scan("\n".join(json.dumps(e) for e in entries).encode())
    assert found["title"] == "Toy pipeline" and found["goals"] == ["build the toy pipeline"]
    assert found["wrote"] == ["/w/main.sqlx"] and found["cwd"] == "/work/clients/acme/toy"
    assert found["last_active"] == "2026-01-05T15:00:00Z"
    for term in ("toy_orders", "frobnitz", "gizmo plan"):
        assert term in found["written"]
    for term in ("toy_readonly", "quux", "sidequest"):
        assert term not in found["written"]


def test_search_ranks_the_session_that_wrote_it_above_ones_that_mentioned_it(
    tmp_path: Path,
) -> None:
    write = _tool("Write", file_path="/w/definitions/toy_orders.sqlx", content="select 1")
    read = _tool("Bash", command="bq query 'select count(*) from toy_orders'")
    _transcript_file(tmp_path, "builder", _assistant(write), _user("old"))
    for n in range(4):  # later sessions that only queried the table
        _transcript_file(tmp_path, f"reader{n}", _assistant(read), _user("newer"))
    _transcript_file(tmp_path, "unrelated", _assistant(_tool("Bash", command="ls")))
    finder = "<command-message>park-find</command-message>\n<command-name>/park-find</command-name>"
    _transcript_file(tmp_path, "finder", _user(finder), _user("toy_orders"))
    vamp_find = "<command-name>/vamp</command-name>\n<command-args>find toy_orders</command-args>"
    _transcript_file(tmp_path, "vamp-finder", _user(vamp_find))
    built_it = _tool("Write", file_path="/w/park.py", content=f"MARK = r'{finder!r}'")
    _transcript_file(tmp_path, "built-the-finder", _assistant(built_it), _user("toy_orders"))
    _transcript_file(tmp_path, "me", _assistant(write))
    found = park.search(["toy_orders"], skip=("me",), folder=tmp_path / "park", claude_dir=tmp_path)
    assert found[0]["session"] == "builder"
    assert {r["session"] for r in found} == {"builder", "built-the-finder"} | {
        f"reader{n}" for n in range(4)
    }
    assert found[0]["evidence"] == {"wake_thread": False, "wrote": ["toy_orders"], "mentioned": []}
    assert found[1]["evidence"]["mentioned"] == ["toy_orders"]
    assert found[0]["score"] == pytest.approx(3 * found[1]["score"], abs=0.1)


def test_search_weighs_a_rare_term_above_a_common_one_and_puts_a_wake_first(
    tmp_path: Path,
) -> None:
    for n in range(5):
        _transcript_file(tmp_path, f"common{n}", _user("bigquery"))
    _transcript_file(tmp_path, "rare", _user("frobnitz"))
    folder = tmp_path / "park"
    folder.mkdir()
    item = {
        "id": "zeller",
        "kind": "session",
        "session": "expired",
        "cwd": "/gone",
        "title": "Toy credentials",
        "line": "waiting on Robin",
        "threads": ["gmail:abc"],
        "artifacts": {"wrote": ["/w/creds.md"]},
        "created": "2026-01-01",
    }
    (folder / "zeller.json").write_text(json.dumps(item))
    found = park.search(["bigquery", "frobnitz"], folder=folder, claude_dir=tmp_path)
    assert found[0]["session"] == "rare"
    threads = ("gmail:fork", "gmail:abc")  # an invite forks the thread a session waits on
    found = park.search(["bigquery"], threads, folder=folder, claude_dir=tmp_path)
    assert found[0]["session"] == "expired" and found[0]["parked"] == "zeller"
    assert found[0]["evidence"]["wake_thread"] and found[0]["wrote"] == ["/w/creds.md"]
    found = park.search(["credentials"], folder=folder, claude_dir=tmp_path)
    assert [r["parked"] for r in found] == ["zeller"]


def test_launch_compacts_a_copy_of_a_session_that_was_never_parked(
    transcript: Path, tmp_path: Path
) -> None:
    session = {"kind": "session", "session": SID, "cwd": str(tmp_path)}
    assert park_cli.launch(session, False, True, transcript)[1] == [
        "claude",
        "--resume",
        SID,
        "--fork-session",
        "/compact",
    ]
    with pytest.raises(click.ClickException, match="never parked"):
        park_cli.launch({**session, "session": "gone"}, False, False, transcript)


def test_cli_open_switches_to_an_open_tab_or_opens_a_workspace(
    transcript: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = []
    tab = park_cli.cmux.ClaudeSurface("workspace:1", "surface:2", "✳ Toy work", SID)
    monkeypatch.setattr(
        park_cli, "find_transcript", lambda s: handoff.find_transcript(s, transcript)
    )
    monkeypatch.setattr(park_cli, "launch", lambda i, f, r: (tmp_path, ["claude", "x y"], None))
    monkeypatch.setattr(park_cli.cmux, "jump", lambda *a: calls.append(("jump", *a)))
    monkeypatch.setattr(
        park_cli.cmux,
        "new_workspace",
        lambda *a, focus=True: calls.append(("new", *a) if focus else ("behind", *a)),
    )
    load = park.load
    monkeypatch.setattr(park, "load", lambda *_: load(tmp_path / "park"))
    monkeypatch.setattr(park_cli, "open_tabs", lambda: {SID: tab})
    runner = CliRunner()
    assert "Toy work" in runner.invoke(park_cli.cli, ["open", SID]).output
    assert calls.pop() == ("jump", "workspace:1", "surface:2")
    runner.invoke(park_cli.cli, ["open", SID, "--fork"])
    assert calls.pop() == ("new", str(tmp_path), "claude 'x y'", None)
    result = runner.invoke(park_cli.cli, ["open", "--cwd", str(tmp_path)], input="Goal: toy\n")
    assert result.exit_code == 0 and calls.pop() == (
        "new",
        str(tmp_path),
        "claude 'Goal: toy'",
        None,
    )
    assert runner.invoke(park_cli.cli, ["open", "nobody"]).exit_code == 1
    session = {"kind": "session", "session": SID}  # behind the purge: his focus stays put
    assert "Already open" in park_cli.open_item(session, behind=True) and not calls
    park_cli.open_item(session | {"session": "closed"}, behind=True)
    assert calls.pop() == ("behind", str(tmp_path), "claude 'x y'", None)


def test_done_keeps_how_the_item_left(tmp_path: Path) -> None:
    park.save({"id": "crab", "created": "x"}, tmp_path)
    park.done({"id": "crab", "created": "x"}, NOW, tmp_path, outcome="dropped")
    left = json.loads((tmp_path / "done" / "20260105170000-crab.json").read_text())
    assert left["outcome"] == "dropped" and left["closed"] == "2026-01-05T17:00:00+00:00"
    assert park.load(tmp_path) == []


FRI = datetime(2026, 1, 9, 15, 0, tzinfo=UTC)
MON = datetime(2026, 1, 12, 9, 0, tzinfo=UTC)
THU_RUN = datetime(2026, 1, 8, 16, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("now", "last", "calls_over", "due"),
    [
        (FRI, None, False, False),  # a call still to come
        (FRI, None, True, True),
        (FRI, FRI.replace(hour=9), True, False),  # already run today
        (FRI, THU_RUN, True, True),  # Thursday's run counted for the week before
        (MON, THU_RUN, False, True),  # Friday's was skipped: Monday morning asks, calls or not
        (MON, FRI.replace(hour=17), False, False),
        (MON.replace(hour=13), THU_RUN, True, False),  # Monday morning only, once
        (datetime(2026, 1, 10, 9, 0, tzinfo=UTC), None, True, False),  # never at the weekend
        (datetime(2026, 1, 13, 9, 0, tzinfo=UTC), None, True, False),  # nor midweek
    ],
)
def test_purge_due_on_friday_after_the_last_call_and_monday_morning_once(
    now: datetime, last: datetime | None, calls_over: bool, due: bool
) -> None:
    assert park.purge_due(now, last, calls_over) is due


def test_last_purge_round_trips_and_survives_a_bad_file(tmp_path: Path) -> None:
    path = tmp_path / "purge.json"
    assert park.last_purge(path) is None
    park.mark_purged(FRI, path)
    assert park.last_purge(path) == FRI
    path.write_text("not json")
    assert park.last_purge(path) is None


def test_expires_in_counts_down_from_the_transcripts_last_change(transcript: Path) -> None:
    path = transcript / "projects" / "-work-toy" / f"{SID}.jsonl"
    changed = NOW.timestamp() - 26 * 86400
    os.utime(path, (changed, changed))
    assert park.expires_in(SID, NOW, transcript) == 4
    (transcript / "settings.json").write_text(json.dumps({"cleanupPeriodDays": 60}))
    assert park.expires_in(SID, NOW, transcript) == 34
    assert park.expires_in("gone", NOW, transcript) is None


# Wakes and the alligator's clock (decisions P10-P12).

T0 = datetime(2026, 1, 5, 14, 0, tzinfo=UTC)


def _parked_item(folder: Path, name: str, tier: str = "week", **extra: object) -> dict:
    item = {"id": name, "kind": "session", "session": f"s-{name}", "tier": tier, "line": "toy"}
    item |= {"cwd": "/work/toy", "created": "2026-01-02T10:00:00+00:00", **extra}
    park.save(item, folder)
    return item


def test_a_wake_comes_in_waits_out_a_call_returns_twice_then_steps_down(tmp_path: Path) -> None:
    log = tmp_path / "wakes.jsonl"
    item = _parked_item(tmp_path, "zeller")
    assert park.wake(
        item, "reply", "Toy replied with the numbers", T0, "Toy Person", "gmail:1", folder=tmp_path
    )

    def tick(minutes: int, quiet: bool = False) -> str | None:
        return park.gator_tick(
            park.load(tmp_path), T0 + timedelta(minutes=minutes), quiet, tmp_path, log
        )

    assert tick(0, quiet=True) is None  # in a call: the entrance waits
    assert tick(5) == "enter"
    assert [tick(m) for m in (10, 15, 25, 35, 60)] == [None, "return", "return", None, None]
    assert park.gators(park.load(tmp_path))[0]["woke"]["repeats"] == 2
    assert tick(5 + 120) is None  # two hours after it surfaced, ignored: a card now
    assert park.gators(park.load(tmp_path)) == []
    assert park.woken(park.load(tmp_path))[0]["woke"]["down"]
    logged = [json.loads(line) for line in log.read_text().splitlines()]
    assert logged == [
        {
            "at": "2026-01-05T16:05:00+00:00",
            "outcome": "ignored",
            "item": "zeller",
            "trigger": "reply",
            "why": "Toy replied with the numbers",
            "from": "Toy Person",
            "thread": "gmail:1",
            "woke": "2026-01-05T14:00:00+00:00",
        }
    ]


def test_wakes_only_add_and_stack_with_the_most_urgent_shown(tmp_path: Path) -> None:
    log = tmp_path / "wakes.jsonl"
    late = _parked_item(tmp_path, "brunk", tier="soon")
    early = _parked_item(tmp_path, "hulls")
    park.wake(early, "blocked", "Toy teammate blocked", T0, folder=tmp_path)
    assert park.gator_tick(park.load(tmp_path), T0, False, tmp_path, log) == "enter"
    assert not park.wake(early, "blocked", "Toy teammate blocked", T0, folder=tmp_path)
    assert not park.wake(early, "fyi", "Toy FYI", T0, folder=tmp_path)  # no stepping it down
    park.wake(late, "only-you", "Toy sign-off", T0 + timedelta(minutes=3), folder=tmp_path)
    # A new wake replays the entrance; the soon item is shown first, with the count.
    assert park.gator_tick(park.load(tmp_path), T0 + timedelta(minutes=4), False, tmp_path, log)
    assert [i["id"] for i in park.gators(park.load(tmp_path))] == ["brunk", "hulls"]
    park.clear_wake(park.find("brunk", tmp_path), "opened", T0, tmp_path, log)
    assert [i["id"] for i in park.gators(park.load(tmp_path))] == ["hulls"]
    assert "woke" not in park.find("brunk", tmp_path)
    # Clearing one shows the next still, with no entrance.
    assert (
        park.gator_tick(park.load(tmp_path), T0 + timedelta(minutes=5), False, tmp_path, log)
        is None
    )
    assert json.loads(log.read_text())["outcome"] == "opened"


def test_the_alligator_writes_only_its_wake_over_a_fresh_read(tmp_path: Path) -> None:
    item = _parked_item(tmp_path, "dees")
    park.wake(item, "reply", "Toy reply", T0, folder=tmp_path)
    items = park.load(tmp_path)
    changed = park.find("dees", tmp_path) | {"line": "toy, retitled meanwhile", "purges": 1}
    park.save(changed, tmp_path)
    park.gator_tick(items, T0, False, tmp_path, tmp_path / "log")
    saved = park.find("dees", tmp_path)
    assert (saved["line"], saved["purges"], "entered" in saved["woke"]) == (
        "toy, retitled meanwhile",
        1,
        True,
    )


def test_done_logs_a_wake_still_on_the_item(tmp_path: Path) -> None:
    item = _parked_item(tmp_path, "tjd")
    park.wake(item, "fyi", "Toy FYI", T0, folder=tmp_path)
    park.done(item, T0, tmp_path, outcome="dropped", log=tmp_path / "log")
    assert json.loads((tmp_path / "log").read_text())["outcome"] == "dropped"


def test_park_wake_takes_a_known_trigger(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _parked_item(tmp_path, "zeller")
    load, save = park.load, park.save
    monkeypatch.setattr(park, "load", lambda *_: load(tmp_path))
    monkeypatch.setattr(park, "save", lambda item, *_: save(item, tmp_path))
    runner = CliRunner()
    bad = runner.invoke(park_cli.cli, ["wake", "zeller", "--trigger", "maybe", "--why", "x"])
    assert bad.exit_code == 2
    ok = runner.invoke(park_cli.cli, ["wake", "zel", "--trigger", "reply", "--why", "Toy reply"])
    assert ok.exit_code == 0 and ok.output == "Woke zeller (reply): Toy reply\n"
    assert load(tmp_path)[0]["woke"]["trigger"] == "reply"


def test_the_purge_tallies_wake_outcomes_since_the_last_purge(tmp_path: Path) -> None:
    log = tmp_path / "wakes.jsonl"
    assert park.wake_tally(None, log) == []
    for at, trigger, outcome in (
        ("2026-01-01T09:00:00+00:00", "reply", "dismissed"),  # before the last purge
        ("2026-01-05T09:00:00+00:00", "fyi", "dismissed"),
        ("2026-01-05T10:00:00+00:00", "reply", "opened"),
        ("2026-01-05T11:00:00+00:00", "reply", "opened"),
        ("2026-01-05T12:00:00+00:00", "reply", "ignored"),
    ):
        with log.open("a") as out:
            out.write(json.dumps({"at": at, "trigger": trigger, "outcome": outcome}) + "\n")
    assert park.wake_tally(datetime(2026, 1, 2, tzinfo=UTC), log) == [
        "reply: 2 opened, 1 ignored",
        "fyi: 1 dismissed",
    ]


def _open_item(**over: object) -> dict:
    item = {"id": "zeller", "kind": "session", "created": "2026-01-05T17:00:00+00:00"}
    brief = "Goal: build the toy\n\nOld session: claude --resume toy-session"
    return item | {"open": ["Rename the toy column", "Tidy up"], "brief": brief} | over


def test_save_replaces_the_file_in_one_step_and_leaves_no_draft(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    park.save(_open_item(), tmp_path)

    def fail(*_: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError):
        park.save(_open_item(brief="half"), tmp_path)
    assert park.load(tmp_path) == [_open_item()]  # the old item whole, and the draft not read


def test_a_closed_loose_end_is_noted_in_the_brief_and_reopens_as_it_was(tmp_path: Path) -> None:
    for brief in (_open_item()["brief"], "Goal: no old session line"):
        item = _open_item(brief=brief)
        park.close_end(item, "Rename the toy column", "TOY-12\ncreated", NOW, tmp_path)
        (saved,) = park.load(tmp_path)
        assert saved["open"] == ["Tidy up"]
        note = "\nHandled since parking (2026-01-05): Rename the toy column: TOY-12 created"
        assert note in saved["brief"]
        assert "Old session:" not in saved["brief"].partition(note)[0]  # above that line
        park.reopen_end(saved, "Rename the toy column", 0, tmp_path)
        assert park.load(tmp_path) == [_open_item(brief=brief)]


def test_restore_undoes_done_even_when_the_name_was_used_again(tmp_path: Path) -> None:
    log = tmp_path / "wakes.jsonl"
    woke = {"at": "2026-01-05T17:00:00+00:00", "trigger": "reply", "why": "Sam wrote back"}
    item = _open_item(woke=woke)
    park.save(item, tmp_path)
    park.done(item, NOW, tmp_path, "dropped", log)
    assert park.load(tmp_path) == []
    assert park.restore("zeller", "2025-12-01T00:00:00+00:00", tmp_path) is None  # another one
    assert park.restore("zeller", item["created"], tmp_path) == item
    assert park.load(tmp_path) == [item] and not list((tmp_path / "done").glob("*"))
    park.done(item, NOW, tmp_path, log=log)
    park.save(_open_item(created="2026-01-06T09:00:00+00:00"), tmp_path)
    back = park.restore("zeller", item["created"], tmp_path)
    assert back and back["id"] != "zeller" and len(park.load(tmp_path)) == 2
