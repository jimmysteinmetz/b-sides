# Park

Parking lets Jimmy close this tab knowing nothing is lost. Every loose end moves to the park
list with a tier, and the session itself is saved with a restart brief and its wake condition.
The list lives on this machine only, apart from Jira and anything shared. The `vamp` command
(from the busybar-desk tool) reads and writes it.

Jimmy's own tags for this park, if any: $ARGUMENTS

When you have no AskUserQuestion tool, you are running *headless* from the close-out with
nobody to answer; the steps below say what changes.

## Steps

1. **Facts.** Run `vamp facts`, adding `--session <id>` when you were told which session you
   are parking. It prints JSON: where the session ran, its client and project, the `Goal:`
   lines of its handoff blocks, the files it wrote, what it changed in other tools, the Jira
   keys it changed or only read, generated tags, the saved project goal, the `titles` of sessions
   already parked in this project, and anything already parked from this session. Done when you hold that JSON.

2. **Goals.** Pin down the three goals the cut line tests against:
   - *Session*: the `Goal:` lines, sharpened by what the conversation shows Jimmy wanted.
   - *Sprint*: when the work has a Jira project (a key in the facts, or the client's board),
     read the active sprint's tickets with the Atlassian connector: `executeRead` operation
     `getJiraBoardSprintData` with `projectKeyOrId`, `boardType: "all"`, `includeIssues: true`.
     Sprint goal fields are usually blank, so the tickets are the sprint's goal. Work with no
     board has no sprint test.
   - *Project*: `project_goal` from the facts. When it is null, draft one or two sentences from
     the README and the sprint tickets, ask Jimmy to confirm or rewrite them, then save with
     `vamp goal <project> "<text>"`. Headless, skip the project test and say in the report
     that the project still needs a goal.
   Done when each goal is known or confirmed absent.

3. **Sweep.** Walk the whole conversation, start to end, and list every open thread: promised
   follow-ups, small related fixes, unanswered questions, replies expected from someone, review
   nits, ideas set aside, things Jimmy said he would do. Then send each one through the cut line:

   | The thread moves... | It goes to |
   |---|---|
   | this session's goal | the restart brief, as open work |
   | a sprint ticket or the project goal, but not this session's goal | a task on the list |
   | none of the three | a task on the list |
   | unclear which | Jimmy: ask with AskUserQuestion, up to four threads per question; headless, a `week` task whose line starts `ask?: ` |

   Cut aggressively: the session keeps only what serves its own goal. Done when every thread
   on your list has a destination, with any already in `parked_before` left out.

4. **Tier** each task, and the session itself, by the table in *Tiers*. Done when every item
   has a tier, and every Soon item names its fact.

5. **Brief.** Write the restart brief: a few hundred words for a fresh session that has never
   seen this one, covering the goal; the decisions made and why; the artifacts (paths, PRs,
   tickets, docs, drafts); what is done and what is open; the traps already found; how to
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
   name, line and tier, then each task's name, line and tier. End with "`vamp resume <session name>` brings this back.
   Safe to close this tab."

## Tiers

| Tier | Use when | Comes back |
|---|---|---|
| `soon` | A fact makes it urgent: someone is waiting, a stated date is close, a client commitment | Next close-out and morning brief |
| `week` | Worth doing and nobody is waiting. The default. | The weekly purge |
| `someday` | Nice to have | The weekly purge, dropped after two untouched |

Urgency rests on facts. A Soon item carries the fact in `fact` ("Casey asked for it by
Friday"); without one, the item is `week`. A stated deadline goes in `due` as YYYY-MM-DD. A task
that is really a ticket for the team starts its line with `ticket?: ` so Jimmy decides at the
purge, where `t` opens it in the team's Jira project; parking itself never writes to Jira.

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
    "brief": "Goal: ...\n...\nOld session: <id>, cwd <cwd>",
    "tags": ["globex"]
  },
  "tasks": [
    {"line": "Rename the status column in the toy view", "tier": "soon",
     "fact": "Casey asked for it by Friday", "due": "2026-12-04", "tags": [],
     "detail": "Column is toy_status in views/toy.sqlx; PR 12 renamed the source field"}
  ]
}
```

Every `line` is a title of 80 characters or fewer that Jimmy scans in `vamp list`; `vamp record`
refuses a longer one. The session `title` names the topic in a few words (40 characters at
most), the way Jimmy would name the tab, and heads its group in `vamp list`. Related sessions
share a group: when this session continues the work behind one of the `titles` in the facts,
reuse that title exactly; otherwise write one that tells it apart from those. The session
`line` ends with what it waits on, since it shows on the session's own row. The `line` names what this session built or decided and what it
waits on, specific enough that Jimmy would recognise it from an email about it. A task's
`detail` carries what a fresh reader needs to act on it: paths, commits, PR numbers, the
criterion. `tags` holds only Jimmy's own tags
from the arguments above; `vamp record` adds the generated ones (client, project, Jira keys,
the kinds of files written, people emailed). Parking a session again replaces its earlier
session item; tasks add to the list.
