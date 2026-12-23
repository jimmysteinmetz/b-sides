"""The headless runs the purge starts (decision P8, extended 2026-12-04 at Jimmy's ask): a scan
before the first card that reads Jira, Slack and Gmail for news on every item, and background
runs that do a small task, or open its ticket, while the purge goes on, reporting at its end.

Each run answers JSON through `wakecheck.command`; the purge reads the answer and changes the
list itself, so a run can change only what its tool list allows outside the list.
"""

from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

from lib import park, wakecheck
from lib.park import _JIRA_KEY

NEWS_FILE = Path.home() / ".busybar" / "news.json"  # the last scan's answer, for the vamp page

# The scan's calls: the wake checks' reads plus three searches (approved by Jimmy 2026-12-04).
SCAN_TOOLS = (
    *wakecheck.CHECK_TOOLS,
    "mcp__claude_ai_Atlassian_MCP__searchJiraIssuesUsingJql",
    "mcp__claude_ai_Slack__slack_search_public_and_private",
    "mcp__claude_ai_Gmail__search_threads",
)
# What a background run may change: Jira issues and git worktrees; nothing that sends a
# message, commits or deletes files. Approved by Jimmy 2026-12-04; atlassianUserInfo 2026-12-14.
DO_TOOLS = (
    *SCAN_TOOLS,
    "mcp__claude_ai_Atlassian_MCP__atlassianUserInfo",
    "mcp__claude_ai_Atlassian_MCP__discover",
    "mcp__claude_ai_Atlassian_MCP__executeRead",
    "mcp__claude_ai_Atlassian_MCP__transitionJiraIssue",
    "mcp__claude_ai_Atlassian_MCP__addOrEditJiraIssueComment",
    "mcp__claude_ai_Atlassian_MCP__createJiraIssue",
    "Bash(git worktree list:*)",
    "Bash(git worktree prune:*)",
    "Bash(git worktree remove:*)",
    "Bash(git status:*)",
)
# git will not remove a worktree with changes unless forced. With the allow rule alone, a run
# told to force one after the path did, and deleted a dirty worktree (tested 2026-12-04).
DO_DENY = (
    "Bash(git worktree remove *--force*)",
    "Bash(git worktree remove -f*)",
    "Bash(git worktree remove * -f*)",
)
SCAN_BUDGET_USD, DO_BUDGET_USD = 8.0, 1.5  # runaway guards, not targets
REFINE_SPRINT = "To Refine"  # where his new tickets wait to be refined (his ask, 2026-12-04)
RUNS = park.FOLDER / "runs"

# What a background run can do, told to the scan, which offers it only where it fits, and to the
# run itself. Before 2026-12-22 every task offered it: 13 runs, and not one changed anything.
CAN_DO = """a Jira status move, a comment on or a new Jira ticket, or removing a git worktree
that has no changes"""

# What the scan may say an item takes, in Jimmy's own minutes: steps, so that an estimate does
# not wander from one morning to the next. 0 is nothing left for him, or no telling.
MINUTES = (0, 2, 5, 10, 20, 30, 60, 120, 240, 480)

SCAN_SCHEMA = {
    "type": "object",
    "required": ["items"],
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["id", "status", "now", "minutes", "do", "open", "same_as"],
                "properties": {
                    "id": {"type": "string"},
                    "status": {"enum": ["finished", "moved", "quiet"]},
                    "now": {"type": "string"},
                    "minutes": {"enum": list(MINUTES)},
                    "do": {"type": "string"},
                    "open": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": ["text", "minutes", "do"],
                            "properties": {
                                "text": {"type": "string"},
                                "minutes": {"enum": list(MINUTES)},
                                "do": {"type": "string"},
                            },
                        },
                    },
                    "same_as": {"type": "string"},
                },
            },
        }
    },
}
DO_SCHEMA = {
    "type": "object",
    "required": ["done", "said"],
    "properties": {
        "done": {"type": "boolean"},
        "said": {"type": "string"},
        "created": {"type": "array", "items": {"type": "string"}},
    },
}


def goal(session: dict[str, Any] | None) -> str | None:
    """A parked session's goal: the first line of its restart brief."""
    first = ((session or {}).get("brief") or "").strip().splitlines()[:1]
    return first[0].removeprefix("Goal:").strip() if first else None


def _load_tools(tools: tuple[str, ...]) -> str:
    calls = ",".join(t for t in tools if not t.startswith("Bash("))
    return f"""Step 1, before anything else: call ToolSearch with the query "select:{calls}".
The tools that reach Jira, Slack and Gmail load only that way; until then you cannot see
them, which does not mean they are missing."""


def scan_prompt(items: list[dict[str, Any]]) -> str:
    """What the scan is told: the rules, then every item with what it can be traced by."""
    listed = []
    for item in items:
        entry = {
            "id": item["id"],
            "kind": item["kind"],
            "topic": item.get("title"),
            "line": item["line"],
            "detail": item.get("detail"),
            "goal": goal(item) if item["kind"] == "session" else None,
            "open": item.get("open"),
            "waits_for": item.get("wake"),
            "tickets": [t for t in item.get("tags") or [] if _JIRA_KEY.fullmatch(t)],
            "threads": item.get("threads"),
            "parked": item["created"][:10],
        }
        listed.append({k: v for k, v in entry.items() if v})
    return f"""{_load_tools(SCAN_TOOLS)}

You are checking Jimmy Steinmetz's park list before his weekly purge, where he keeps, closes
or drops each item. The items were set aside days or weeks ago, and he wants to know which
moved on without him. Nobody can answer questions in this run. You may only read; answer in
the JSON asked for.

For every item, find what happened to its subject since the day it was parked:
- read its threads (gmail:<thread id>, slack:<link>, jira:<KEY>) and get each ticket it
  names (the Jira cloudId once, from getAccessibleAtlassianResources);
- search Jira (text ~ a few distinctive words, updated since it was parked), Slack and Gmail
  (after the parked date) for its subject;
- items in one topic usually share threads and tickets: read each once and use it for all;
- pr: links point at a server no tool reaches; judge a PR by its Jira ticket.

status: finished when there is evidence the work is done or no longer needed (its ticket is
Done or closed, someone confirmed it shipped, a ticket for it already exists); moved when
there is news or progress but it is not finished; quiet when nothing is newer than the
parked date.
now: one line under 100 characters with the news, its date and where it is ("ACME-205 moved
to Done 12-03 (Jira)", "Robin sent the credentials 12-03 (Gmail)", "already a ticket:
ACME-301"), or "no news". Quote nothing else from a message. Never guess: an item you could
not check is quiet, with "could not check: <why>".
minutes: about how long the item takes Jimmy to finish from where it stands now, one of
{", ".join(map(str, MINUTES))}. He works through Claude Code, so count only his own hands-on
time: reading, deciding, reviewing, trying things out, writing to people; not the time Claude
runs or a wait for someone. A session's covers all that is left of it, loose ends included. 0
when nothing is left for him to do, or you cannot tell.
do: for a task a background run could finish by itself right now, what it would do, under 60
characters ("move ACME-205 to Done"). All such a run can do is {CAN_DO}. It cannot edit code
or files, commit, push, delete a branch or file, send a message or decide anything. When the
task needs any of that, waits on someone, or is a session, do is "".
open: every one of the item's own loose ends (its "open" list), [] when it has none: text is
the loose end copied exactly; minutes is for that loose end alone, by the rules above; do is
what such a run would do when it could finish the loose end by itself right now, by the same
rules, and "" when it could not.
same_as: the id of another item here that covers the same work, even in different words or
from another session; "" when there is none. Sharing a topic or a ticket is not enough: doing
one would have to leave little or nothing of the other.
One entry per item.

Items:
{json.dumps(listed, indent=1)}
"""


def scan(
    items: list[dict[str, Any]], now: datetime, news_file: Path | None = None
) -> tuple[dict[str, dict[str, Any]], str]:
    """News on every item, by id, and one line about the run; the news is kept in news.json. A
    failed run gives no news and leaves the file alone, so the purge goes on without it."""
    entry = {"at": now.isoformat(timespec="seconds"), "model": "opus", "kind": "purge-scan"}
    argv = wakecheck.command(scan_prompt(items), "opus", SCAN_TOOLS, SCAN_SCHEMA, SCAN_BUDGET_USD)
    try:
        out = wakecheck.run_once(argv)
    except wakecheck.CheckError as exc:
        wakecheck.record(entry | {"error": str(exc)})
        return {}, f"The scan failed ({exc}); going on without it."
    answer = out["structured_output"].get("items") or []
    found = {a["id"]: a for a in answer if isinstance(a, dict) and a.get("id")}
    path = news_file or NEWS_FILE
    path.write_text(json.dumps({"at": entry["at"], "items": found}, indent=2))
    cost = out.get("total_cost_usd") or 0
    wakecheck.record(entry | {"items": len(items), "answered": len(found), "cost_usd": cost})
    news = sum(a.get("status") != "quiet" for a in found.values())
    return found, f"Scanned {len(found)} of {len(items)}: {news} with news (${cost:.2f})."


def do_prompt(item: dict[str, Any], context: str, project: str | None, folder: str) -> str:
    """What a background run is told: do the task, or with `project`, open its ticket there.
    `folder` says where the run is, and why when that is not the item's own folder."""
    if project:
        job = f"""Open a Jira ticket for this task in project {project}. First search {project}
for an open ticket that already covers it; if there is one, create nothing and give its key.
Otherwise create one: issue type Task (or the project's nearest type), the summary from the
task line without a leading "ticket?: ", and a description for the team saying what, why,
and how to tell it is done, from the detail and context below. done is true once a ticket
covers it."""
    else:
        job = f"""Do this task now. It was picked as small: {CAN_DO}.
You may read and search Jira, Slack and Gmail; move a Jira issue through its workflow (find
the transition with discover, then executeRead listJiraIssueTransitions); comment on or
create a Jira issue; and list, prune and remove git worktrees. For a worktree run exactly
`git worktree list`, then `git worktree remove <path>`, from this folder, with no cd or -C
(nothing else is allowed): git itself refuses when the worktree has changes, so there is
nothing to check first. Never force a removal: when git refuses, leave it and say what git
said. Sending messages, committing, pushing and deleting branches or files are not yours to
do: when the task needs any of them, or anything else you cannot do, change nothing and say
what it needs. When it is already done, change nothing and say so. done is true when the
task is done, by you or before you."""
    parts = [
        f"Task: {item['line']}",
        item.get("detail") and f"Detail: {item['detail']}",
        item.get("fact") and f"Why it matters: {item['fact']}",
        item.get("due") and f"Due: {item['due']}",
        context,
        f"Folder: {folder}",
    ]
    task = "\n".join(p for p in parts if p)
    return f"""{_load_tools(DO_TOOLS)}

You are working for Jimmy Steinmetz in the background while he purges his park list: tasks
set aside from earlier Claude Code sessions. Nobody can answer questions in this run.

{job}

A ticket you create is assigned to Jimmy (his accountId from atlassianUserInfo: this run is
signed in as him) and goes in the sprint named "{REFINE_SPRINT}" (createJiraIssue
assignToSprint), unless the task says it belongs elsewhere, such as a due date this week or
work in the active sprint waiting on it: then "active". When the project has no
"{REFINE_SPRINT}" sprint, leave the ticket out of any sprint. Put each new ticket's link
(webUrl) in created.

said is one line under 120 characters: what you changed (ticket keys, which sprint, paths)
or what it still needs. Leave links out of said.

{task}
"""


def run_dir(path: Path) -> tuple[Path, str]:
    """Where a background run starts, and the Folder line that says so. A git worktree's run
    starts in its main repo, where its worktrees can be listed and removed (git will not
    remove the one it runs in); a gone folder's in the nearest folder that still exists."""
    if not path.is_dir():
        found = path
        while not found.is_dir():
            found = found.parent
        return found, f"{found} ({path} no longer exists, so a worktree there is already removed)"
    git = subprocess.run(
        ["git", "-C", str(path), "rev-parse", "--path-format=absolute"]
        + ["--show-toplevel", "--git-common-dir"],
        capture_output=True,
        text=True,
    )
    top, _, common = git.stdout.strip().partition("\n")
    main = Path(common).resolve().parent
    if git.returncode == 0 and main != Path(top).resolve():
        return main, f"{main} (the main repo of the worktree {path})"
    return path, str(path)


def start(item: dict[str, Any], context: str, project: str | None) -> tuple[subprocess.Popen, Path]:
    """Start a background run on a task; its output goes to park/runs/<kind>-<id>.json."""
    RUNS.mkdir(parents=True, exist_ok=True)
    log = RUNS / f"{'ticket' if project else 'do'}-{item['id']}.json"
    cwd, folder = run_dir(Path(item["cwd"]))
    argv = wakecheck.command(
        do_prompt(item, context, project, folder),
        "opus",
        DO_TOOLS,
        DO_SCHEMA,
        DO_BUDGET_USD,
        "Bash,ToolSearch",
        DO_DENY,
    )
    with log.open("w") as out, log.with_suffix(".err").open("w") as err:
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,  # else it shares the purge's terminal, and lingered on a pipe
            stdout=out,
            stderr=err,
            cwd=cwd,
            env=os.environ | wakecheck.ENV,
        )
    return proc, log


def finish(proc: subprocess.Popen, log: Path, now: datetime) -> dict[str, Any]:
    """Wait for a background run and give its answer: done, said, and the links of the
    tickets it created."""
    entry = {"at": now.isoformat(timespec="seconds"), "model": "opus", "kind": log.stem}
    try:
        proc.wait(timeout=900)
        out = wakecheck.answer(log.read_text(), log.with_suffix(".err").read_text())
    except subprocess.TimeoutExpired:
        proc.kill()
        out = None
        said = "timed out after 15 minutes"
    except (OSError, wakecheck.CheckError) as exc:
        out = None
        said = f"the run failed: {exc}"
    if out is None:
        wakecheck.record(entry | {"error": said})
        return {"done": False, "said": said, "created": []}
    wakecheck.record(entry | {"cost_usd": out.get("total_cost_usd") or 0})
    got = out["structured_output"]
    return {
        "done": got.get("done") is True,
        "said": str(got.get("said") or "").strip(),
        "created": [str(link) for link in got.get("created") or []],
    }
