# Park

Parking lets Jimmy close this tab knowing nothing is lost. The session goes on the park list as
one row, with its loose ends inside it, a restart brief and its wake condition. One session, one
row: he reads every row at the purge, so a loose end gets a row of its own only when he said he
would pick it up separately.
The list lives on this machine only, apart from Jira and anything shared. The `vamp` command
(from the busybar-desk tool) reads and writes it.

Jimmy's own tags for this park, if any: $ARGUMENTS

When you have no AskUserQuestion tool, you are running *headless* from the close-out with
nobody to answer; the steps below say what changes.

## Steps

1. **Facts.** Run `vamp facts`, adding `--session <id>` when you were told which session you
   are parking. It prints JSON: where the session ran, its client and project, the `Goal:`
   lines of its handoff blocks, the files it wrote, what it changed in other tools, the Jira
   keys it changed or only read, generated tags, the saved project goal, the `board` its tickets
   go to, the `titles` of sessions already parked in this project with their `open` loose ends,
   and anything already parked from this session (`parked_before`). Done when you hold that JSON.

2. **Goals and board.** Pin down the goals, which tell a loose end from noise:
   - *Session*: the `Goal:` lines, sharpened by what the conversation shows Jimmy wanted.
   - *Sprint*: when the work has a Jira project (a key in the facts, or the client's board),
     read the active sprint's tickets with the Atlassian connector: `executeRead` operation
     `getJiraBoardSprintData` with `projectKeyOrId`, `boardType: "all"`, `includeIssues: true`.
     Sprint goal fields are usually blank, so the tickets are the sprint's goal. Work with no
     board has no sprint goal.
   - *Project*: `project_goal` from the facts. When it is null, draft one or two sentences from
     the README and the sprint tickets, ask Jimmy to confirm or rewrite them, then save with
     `vamp goal <project> "<text>"`. Headless, say in the report that the project still needs
     a goal.
   - *Board*: when `board` is `"unknown"`, ask Jimmy for a link to the project's Jira board, with
     "No board" as an option (internal work has none), and save the answer with
     `vamp board <project> <link>` or `vamp board <project> none`. Headless, say in the report
     that the board is still unknown.
   Done when each is known or confirmed absent.

3. **Sweep.** Walk the whole conversation, start to end, and list every open thread: promised
   follow-ups, small related fixes, unanswered questions, replies expected from someone, review
   nits, ideas set aside, things Jimmy said he would do. When `parked_before` has this session, its
   `open` lines are threads too, unless they are done by now. Then place each one:

   | The thread is... | It goes to |
   |---|---|
   | still to do, whatever goal it serves | the session's `open` list, one line each, with its detail in the brief |
   | something Jimmy said in this conversation he would pick up separately or in a later session | a task, with his words quoted in `asked` |
   | already in the `open` list of a different session in `titles`, or a task in `parked_before` | nowhere: it is covered |
   | an idea nobody asked for that moves none of the goals | the report, as left out |

   Your own suggestions, follow-ups and next steps are never tasks, however useful or urgent;
   they are `open` lines. When unsure whether his words set something aside, it is an `open`
   line. Most parks have no tasks at all. Done when every thread on your list has a place.

4. **Tier** the session, and any task, by the table in *Tiers*. The most urgent loose end sets
   the session's tier. Done when every item has a tier, and every Soon item names its fact.

5. **Brief.** Write the restart brief: a few hundred words for a fresh session that has never
   seen this one, covering the goal; the decisions made and why; the artifacts (paths, PRs,
   tickets, docs, drafts); what is done; each `open` line with what a fresh reader needs to act
   on it (paths, commits, PR numbers, the criterion); the traps already found; how to
   check the work. End it with `Old session: <session id>, cwd <cwd>`.

6. **Wake.** Name what would bring Jimmy back to this session, in one line ("Robin replies with
   the Globex credentials"). When it is a specific thread, ticket or PR you can identify from
   the conversation, add it to `threads` as `gmail:<thread id>`, `slack:<permalink>`,
   `jira:<KEY-123>` or `pr:<url>`. Leave `threads` empty rather than guess.

7. **Record.** Pipe the record (format below) to `vamp record` with a quoted heredoc, adding
   the same `--session` as step 1. On an error, fix the record and send it again. Done when
   `vamp record` prints a line for every item. Headless, a heredoc is refused, so pass the
   record as one argument instead, on one line in single quotes, with every apostrophe
   written as `\u0027`: `vamp record --session <id> '<record>'`.

8. **Report** in a few lines, each item by the name `vamp record` gave it: the session's title,
   name, line, tier and number of loose ends, then any task's name, line and tier, then one line
   naming what you left out, if anything. End with "`vamp resume <session name>` brings this
   back. Safe to close this tab."

## Tiers

| Tier | Use when | Comes back |
|---|---|---|
| `soon` | A fact makes it urgent: someone is waiting, a stated date is close, a client commitment | Next close-out and morning brief |
| `week` | Worth doing and nobody is waiting. The default. | The weekly purge |
| `someday` | Nice to have | The weekly purge, dropped after two untouched |

Urgency rests on facts. A Soon item carries the fact in `fact` ("Casey asked for it by
Friday"); without one, the item is `week`. A stated deadline goes in `due` as YYYY-MM-DD. When
the project has a board, an `open` line or task that is really a ticket for the team starts with
`ticket?: ` so Jimmy decides later; parking itself never writes to Jira.

## Record format

```json
{
  "session": {
    "title": "Toy pipeline Dataform build",
    "line": "Toy pipeline Dataform build; waiting on Robin for credentials",
    "tier": "week",
    "fact": null,
    "due": null,
    "wake": "Robin replies with the Globex credentials",
    "threads": ["gmail:18c2f0a9d1e"],
    "open": ["Rename the status column in the toy view", "ticket?: Backfill the toy history"],
    "brief": "Goal: ...\n...\nOld session: <id>, cwd <cwd>",
    "tags": ["globex"]
  },
  "tasks": [
    {"line": "Move the toy dashboard to the new theme", "tier": "soon",
     "asked": "I'll pick the theme up in a separate session",
     "fact": "Casey asked for it by Friday", "due": "2026-12-04", "tags": [],
     "detail": "Dashboard is dash/toy.json; PR 12 added the theme"}
  ]
}
```

Every `line` is a title of 80 characters or fewer that Jimmy scans in `vamp list`; `vamp record`
refuses a longer one. The session `title` names the topic in a few words (40 characters at
most), the way Jimmy would name the tab, and heads its group in `vamp list`. Related sessions
share a group: when this session continues the work behind one of the `titles` in the facts,
reuse that title exactly; otherwise write one that tells it apart from those. The session
`line` ends with what it waits on, since it shows on the session's own row. The `line` names what this session built or decided and what it
waits on, specific enough that Jimmy would recognise it from an email about it. Each `open` line
is short enough to scan and names its ticket or PR when it has one. `tasks` is usually `[]`;
`vamp record` refuses a task without `asked`, his words from the conversation, copied and not
paraphrased. A task's
`detail` carries what a fresh reader needs to act on it: paths, commits, PR numbers, the
criterion. `tags` holds only Jimmy's own tags
from the arguments above; `vamp record` adds the generated ones (client, project, Jira keys,
the kinds of files written, people emailed). Parking a session again replaces its earlier
session item, so list every loose end still open, not only new ones; tasks add to the list.
