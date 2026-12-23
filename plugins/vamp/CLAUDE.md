# Busy Bar desk panel

A 72x16 LED panel on the owner's desk (a Busy Bar, facing him) and the `vamp` queue in cmux.
Together they show which Claude Code sessions are waiting on him, how many minutes each
needs, and how long until his next call. The point is to cut his re-entry cost into waiting
sessions, so every change is judged by one question: does it make the next session easier
to pick, without pulling his eye while he works?

Flow: cmux + `~/.claude/sessions` -> `lib/handoff.py` (cards) -> `tools/bar.py`
`current_panel` -> `lib/busybar/scenes.py` (frame) -> `lib/busybar/device.py` (the Bar),
plus one sidebar pill per cmux workspace.

Open work, the decisions already made with their reasons, and what is still unverified
live in `~/.claude/plans/i-just-purchased-this-rippling-floyd.md`. Read its Decisions and
Progress sections before changing behaviour or picking up an unfinished phase.

## Working here

- One command, `vamp` (`tools/vamp.py`), mounts every user verb of `queue`, `park` and `bar`
  (eod, morning, brief, purge, list, show, open, resume, done, archived, unarchive, goal, board,
  sweep, focus, cancel, line); plumbing (facts, record, search, wake, check, daemon, calendar-login, preview, panel,
  push) is hidden from `--help`. The `/vamp` skill (`skills/vamp/SKILL.md`; `~/.claude/skills/vamp` links here) takes the
  same verbs in Claude. `queue`, `park`, `bar`, `/park` and `/park-find` are aliases until the
  2026-12-16 retro; then drop them from `pyproject.toml` and `~/.claude/skills`. New verbs go
  in `vamp`, never as a new top-level command or skill.
- Self-contained uv project: `uv run pytest`, `uv run ruff check .`, `uv run vamp --help`,
  `uv run vamp`. Run from this directory.
- The always-on daemon is the launchd job `com.jstooling.busybar`
  (`~/Library/LaunchAgents/com.jstooling.busybar.plist`, log `~/.busybar/daemon.log`). It
  runs the installed copy under `~/.local/share/uv/tools/busybar-desk`, so a branch switch
  cannot pull its code away, and keeps running old code until reinstalled:
  `uv tool install --reinstall .`, then
  `launchctl kickstart -k gui/$(id -u)/com.jstooling.busybar`, then confirm on the device.
  Only one daemon draws at a time (`~/.busybar/daemon.lock`); a second one waits its turn.
- launchd must start it through `uv` (`uv run --no-project --python <tool venv python> -m
  tools.bar daemon`). macOS lets a background job reach the Bar only if the program launchd
  starts holds Local Network permission, and uv has it; started as Python directly, every
  request fails with "No route to host".
- Verify without seeing the LEDs by reading the Bar's screen buffer back
  (`BusyBar("10.0.4.20").frame("front")`), at least 50 ms after a draw; sooner returns the
  previous frame. Then ask the owner to look, since the buffer is not the LEDs.
- A new or changed panel state gets a `gallery()` entry in `tools/bar.py` and a test on
  the pixel grid in `tests/test_busybar_scenes.py`. Then `uv run vamp preview <dir>` and
  publish `<dir>/bot-queue-panels.html` to https://claude.ai/artifact/JiS3hv6nyb2GMuuwhAvagk.
- Test fixtures and the preview page use invented names. Real session and client names
  stay on the machine.
- This folder is public (b-sides). The generic casts (BOTS, CRITTERS) live in
  `lib/busybar/characters.py`; the owner's own load from `~/.busybar/characters.json`,
  which stays off GitHub. No employer, client or licensed-character names in the repo.

## The page

- `http://127.0.0.1:8267/` is the park list, `/#purge` the weekly purge (his ask, 2026-12-22; spec
  and reasons in `~/.claude/plans/vamp-local-page.md`). `tools/page.py` serves `tools/page.html`,
  one file with plain CSS and JS, on a thread of the daemon: a problem with the page is one line
  in `daemon.log` and never stops the Bar. `vamp purge` opens it, and so does `vamp list` in a
  terminal; piped or run by Claude, `vamp list` prints text. `vamp purge --keys` is the older
  key-by-key purge: delete it, `agent_queue.purge` and what only it uses once two real purges
  have gone through the page.
- The park files stay the only source of truth. The server keeps only the runs and the scan in
  progress, so `launchctl kickstart -k` ends those: check the page shows none before reinstalling.
  Every action reads its item again by exact id and `created` and answers 409 when it changed.
- These buttons start programs, and any website he visits can send requests to 127.0.0.1. Keep
  all of it: bound to 127.0.0.1, `Host` checked, changes only by a JSON POST whose `Origin` is the
  page, no CORS header, a CSP with nonces, and every value put in the page as text (lines, wakes
  and news carry what other people wrote), with links only to `https:`.
- An action shows only where it can work: Do it when the scan names a job for exactly that task or
  loose end, Ticket when the project has a board. Closing a loose end notes it in the brief, above
  `Old session:`, since a session whose transcript is gone restarts from the brief alone. Split
  out gives a loose end its own row: that click is the `asked` a task needs. Loose ends sit
  folded inside their row, and show unasked during a purge until the row is decided.
- A ticket key becomes a link only when its project's Jira site is in `~/.busybar/jira-sites.json`,
  which `park.set_board` fills from a pasted board link (a bare key names no site). `slack:` and
  `pr:` threads are links already; `gmail:` ones hold only an id, so they stay text.
- The news scan (`purgerun.scan`) keeps its answer in `~/.busybar/news.json`. It runs from the
  page's Refresh news, when a purge starts on news over a day old, and by itself on weekday
  mornings at 7:00, or when the Mac wakes if that is before noon (`Desk.morning`, one try a day;
  his ask, 2026-12-22). The daemon's launchd `PATH` needs `~/.local/bin`, where `claude` is.
- Order (his asks, 2026-12-23): highlighted rows, then woken ones, then the rest, then snoozed
  ones; Up and Down work only inside one of those. By default the rest go by tier, then the
  quickest to finish first, with no estimate last; the topic no longer keeps rows together. `place` on an item is where he put it,
  and lasts; the first move gives every row one, and a row parked later goes after the row it
  would have followed. Default order, shown once a row has a place, takes them all off. `today` is `{"on": <date>, "as": "highlight" | "snooze"}` and counts only on
  that date, so nothing has to clear it. Parking a session again keeps both. They change the page
  only: `vamp list` as text and the Bar do not read them, and a purge hides the marks and buttons.
- The times on rows and loose ends are his hands-on minutes, as on the Bar, judged by the news scan
  (`minutes` in `news.json`, in the steps of `purgerun.MINUTES`), so a row parked or split out since
  the last scan has none until the next one. Each has an icon to scan by (his ask, 2026-12-23;
  `PACE` in `page.html`): racecar under 10 min, car under 30, walker up to 1 h, turtle over.
- `/#time` (By time) is the same data on one line each, the quickest first, for a gap before a call:
  every loose end, and every row as a whole, since a row can need more than its loose ends do.
  Snoozed ones come last. `/#row-<name>` opens that row on the list.
- On the page olive means a wake, orange out of time or failed, bronze dealt with (the bricks
  under the purge's count), blue a link or the keyboard's place. No colour carries anything the
  words do not.

## Panel rules

- Calm: a frame changes only when the state behind it changes. The only motion is the
  one-shots at boundaries (queue cleared, countdown ended, close-out). No sound.
- The alligator is the one deliberate exception (plan decisions P10-P12): when a parked item
  wakes with the reply he was waiting for, something only he can do, or a teammate blocked,
  it surfaces on the left in place of the queue and snaps twice, with one short snap from the
  Bar's speaker (`snap.wav`, raw PCM made in `device.py`, uploaded once per run). Still
  unhandled ten minutes after it last played, it comes back silent and vicious with a red eye,
  twice at most. In a call or focus countdown only its eye shows and the entrance waits.
  Ignored two hours after it surfaced, it steps down to a card in the queue.
- One meaning per colour. Green block: the session to open first, the first in line that
  fits before the clock on the right runs out; none when nothing fits. Floor bricks: one per
  session dealt with today (answered, read or closed), laid from the right in bronze; once 18
  fill the floor, each one turns the next brick from the right silver, then gold (54 make an
  all-gold floor, which stays). The count is in `~/.busybar/cleared.json` and starts over
  each day. Orange: a call is 5 minutes away, or a source is unreadable. Grey: a session
  still working, or everything, floor included, while he is in a call or focus countdown.
  White: values. Cyan: labels. Olive over blue water: the alligator. Red: its eye once it has
  had to come back, and nothing else.
- Every colour must change what he does next or how the day feels. On 2026-12-01 he dropped
  the asked/finished/aged block colours ("different flavors of needs your attention") and the
  always-on brick floor, which carried nothing. Keep the bottom rows dark otherwise. The same
  day he filled the gold floor before lunch and asked for metals: bronze, then silver, then
  gold, so a full floor still has somewhere to go.
- The number above a head is the owner's hands-on minutes, from the `Time:` line of the
  session's handoff block. It is grey when it will not fit before the clock on the right runs
  out: the next busy event, or a sweep if it ends first.
- The clock counts down to the next timed busy event, solo ones included (a pickup or other hard
  stop counts). Focus time, out of office, working location, declined, free and
  all-day events never count. Call hours, the first call and the day shape count calls only.
- A session keeps its character from when it starts working until he has dealt with it
  (`~/.busybar/cast.json` carries this across daemon restarts).
- Friday once the last call is over, and Monday morning when Friday's was skipped, the clock
  gives way to `PURGE` over the park list's count until `vamp purge` runs (its last run is
  in `~/.busybar/purge.json`). A call, a countdown and the orange five-minute clock still win.
- Urgency comes from facts (asked vs finished, a stated `Due:` date, client directory),
  never from an agent's own rating.
- An unreadable source shows `CAL ?` or `CMUX ?` rather than an old value, and every
  drawing expires after 180 s so a dead daemon leaves a dark panel. A live panel with
  nothing to show keeps one dim pixel lit in the bottom-right corner, so dark still means off.

## Couplings no file confesses

- The `-- handoff --` block is defined in the owner's global `~/.claude/CLAUDE.md` and
  parsed by `lib/handoff.py`. Change the two together, and show him the global wording
  before writing it.
- `lib/auth.py` is a copy of `lib/auth.py` in the owner's private tools repo. Both read the
  same calendar token, so that repo's `today` and `timesheet` tools depend on
  `vamp calendar-login` too.
- cmux is read-only to this project, with six exceptions the owner asked for: the sidebar
  pill (`set-status bar`), the queue's jump key, which moves his focus only when he
  presses it, the close-out closing the tabs of parked and finished sessions after his
  one confirmation (`close-surface --force`, approved 2026-12-02; cmux refuses a workspace's
  last tab, so then `workspace close --force` closes its workspace), and `vamp open` opening
  the session he picked in the finder in a new workspace (`new-workspace --focus true`, or a
  jump when it is already open; decision P6), and the purge's `r` opening an item in a new
  workspace behind the purge (`--focus false`, decision P8), and opening a woken item from
  the alligator's Start, `vamp gator` or its number in the queue (`open_item` in `tools/park.py`, the same
  as `vamp open`; decision P12), and the page's Open, which is `open_item` too, brings cmux to
  the front, and during a purge opens behind it instead.
- In its default socket mode cmux answers only its own descendants, so the launchd daemon
  needs `"socketControlMode": "allowAll"` in `~/.config/cmux/cmux.json` and shows `CMUX ?`
  without it. Password mode was tried on 2026-11-20 and locked out cmux's own tools. The
  plan's Progress section says which mode is live.
- Countdowns (`vamp sweep`, `vamp focus`, `vamp cancel`, the queue's `s` and `f`) live in
  `~/.busybar/countdown.json`. Starting one runs the macOS Shortcut `Bar Focus On`; the
  daemon notices the end, runs `Bar Focus Off` and plays the one-shot. The owner made both
  Shortcuts by hand (one Set Focus action each, Do Not Disturb), so renaming them here
  breaks muting without an error. Starts, ends and queue jumps go to `~/.busybar/log.jsonl`
  for the timesheet draft. While a countdown runs the daemon holds `caffeinate -i` until its
  end, because a sleeping Mac stops drawing and the Bar goes dark mid-timer.
- Close-out (`vamp eod`) writes `~/.busybar/closeout/<date>.json`; that file existing is
  the daemon's only signal to play the dozing one-shot and draw a blank panel, controls
  ignored, until the date changes. Deleting today's file brings the panel back. The file is
  also uploaded with the owner's gcloud application-default login to
  `gs://$BUSYBAR_CLOSEOUT_BUCKET/closeout/` for the morning brief job (unset: kept locally,
  with a note). It holds real session titles and client names, so keep the bucket inside
  your employer's GCP org. Drive for
  desktop is not an option: macOS keeps cmux out of `~/Library/CloudStorage`.
  `vamp morning` reads the newest file back: what was carried over, with its next step,
  then the park list's soon items. `vamp brief` sends that review plus today's calendar
  (`lib/brief.py`: titles, attendee names, agenda text cut before any join link or passcode)
  to Gemini on Vertex AI in `$BUSYBAR_GCP_PROJECT` with the owner's application-default
  login, and prints the written brief he reads first thing. He runs it by hand; the plan's
  audio job is not built.
- `/vamp park` is `skills/vamp/park.md`, reached through `~/.claude/skills/vamp` so it runs
  in every repo. It drives `vamp facts` and `vamp record`
  (`lib/park.py`, `tools/park.py`): `vamp facts` reads the transcript, `vamp record` takes the
  skill's JSON. The record format is written out in both places; change them together. Items
  are one JSON file each in `~/.busybar/park/`; project goals are in
  `~/.busybar/project-goals.json`. The list is one row per parked session (his ask,
  2026-12-22, replacing P3's cut line, which had made 116 tasks from 21 sessions): loose ends
  sit in the session's `open` list and its brief, and `record` refuses a task without `asked`,
  his own words saying he will pick it up separately. Each project's Jira board is in
  `~/.busybar/project-boards.json` (`vamp board <project> <link|none>`); parking asks for it
  when it is unknown. The design (decisions P1-P13) is section 8 of the plan.
  The close-out's `p` runs the skill headlessly with `park.headless()`, whose tool list the
  owner approves before any change. `--restricted` skips user skills, so it sends the skill's
  text as the prompt rather than `/vamp park`. `CMUX_CLAUDE_HOOKS_DISABLED=1` keeps cmux's claude
  wrapper from tying that copy to the close-out's own tab. Its output goes to
  `~/.busybar/park/runs/<session>.log`.
- `vamp purge --keys` walks the park list by topic, one key per item (decision P8; the page does
  the same with buttons, see The page): Enter keeps and
  counts one more purge survived (`purges`), `d` done (handled), `x` drop (not doing it; both
  move the item to `park/done/`, differing only in `outcome`), `a` archive (maybe later: the
  whole item moves to `park/archive/`, which `load()` never reads, so it leaves the list, the
  Bar and the wake checks until `vamp unarchive <name>`; `vamp archived` lists them; an archived
  item's name goes back to the pool and it is filed under a fresh word, which `unarchive`
  keeps unless the list has it; parking an archived session again replaces it; his asks,
  2026-12-14), `r` opens it in a new workspace behind the purge. After two purges kept untouched, Enter drops and `k` keeps. A parked
  session whose transcript Claude Code deletes within a week (`cleanupPeriodDays`, 30 by
  default, from the file's last change) says so. Each topic gets a header with its session's
  goal (the brief's first line), what it waited on and when it was last worked, read from
  `park/done/` when the session is already closed. Extended 2026-12-04 at his ask
  (`lib/purgerun.py`): first a headless Opus scan reads Jira, Slack and Gmail for news on
  every item (`SCAN_TOOLS`: the wake checks' reads plus three searches) and each card shows it
  as `Now:`, and names an item covering the same work as `Same as:`. On a task, `g` does it,
  shown only when the scan says what a run would `do` (`CAN_DO`; offered on every task before
  2026-12-22, it ran 13 times and changed nothing), and `t` opens its ticket on the project's
  saved board, shown only when it has one, each as a background `claude -p` (`DO_TOOLS`, `DO_DENY`)
  whose answer, at the end of the purge, moves the item to `park/done/` (`done` or `ticketed`)
  or leaves it with the reason, with a link under it for each ticket it created. A ticket is
  assigned to him (`atlassianUserInfo`, since the runs sign in as him) and goes in the
  `REFINE_SPRINT` sprint unless the task says otherwise (his ask, 2026-12-04). A worktree's
  run starts in its main repo (`run_dir`), since the allow rules take no `cd` or `-C` (Claude
  Code refuses `cd` with git in `dontAsk` mode, and `git -C * ...` would match a commit), and a
  gone folder is said to be already removed. The runs get `/dev/null` for stdin: inheriting a
  pipe kept one alive 16 minutes after it answered, and the purge's own terminal is his keys.
  Both tool lists are the owner's to approve before any change.
  `DO_DENY` is load-bearing: with the allow rule alone, a forced `git worktree remove` ran.
  The runs log cost to `checks.jsonl` with a `kind`, which keeps them from counting as the
  scheduled Opus review. Their output is in `park/runs/`. Tests never start a real run
  (`tests/conftest.py`).
- Wakes (decisions P9-P12) sit on a park item as `woke` until he clears them; checks only add.
  `vamp wake <name> --trigger reply|only-you|blocked|fyi --why ... [--from] [--thread]` is how
  anything puts one there, and is the interface for the wake checks (plan step 5). The daemon
  runs the alligator's clock in `park.gator_tick` and writes back only `woke`, over a fresh
  read, so a park or purge at the same moment keeps its change. Start opens the item the
  alligator shows and Back dismisses it, but only while it is up full size; in a call or
  focus countdown the buttons keep their usual meaning. In the queue, wakes take the first
  numbers and `x` dismisses the first. Every outcome (opened, dismissed, ignored, done,
  dropped) is a line in `~/.busybar/wakes.jsonl`, for the wake checks to learn from.
- The wake checks (`vamp check`, `lib/wakecheck.py`, decision P9) run from the launchd job
  `com.jstooling.busybar.wake` every quarter hour and exit at once outside weekdays
  7:00-19:00: Opus at 7, 12 and 19 (or the first run after, if the Mac slept), Haiku between.
  Each is a headless `claude -p --restricted` with only ToolSearch and the read-only connector
  calls in `CHECK_TOOLS`, whose list the owner approves before any change. It answers JSON;
  `decide` checks it and `apply` writes it, so the model changes nothing itself. Each thread's
  newest message is kept on the item as `seen`. Haiku can wake only on a thread whose newest
  message changed, which stops reworded news replaying the alligator; the Opus review may also
  raise an FYI, unless the owner already dealt with that message (`mark` in `wakes.jsonl`).
  `MCP_CONNECTION_NONBLOCKING=false` is load-bearing: without it the connectors attach after
  the first turn and the model often answers without reading anything. Long Gmail threads are
  read message by message from the snippet, since one quoted reply can pass the tool output
  limit. `pr:` threads are not read (no connector reaches a self-hosted PR server). Runs, changes and
  cost go to `~/.busybar/checks.jsonl`; `vamp check --model haiku --dry-run` shows what a run
  would change without saving. The purge opens with how wakes were handled since the last one.
- `/vamp find` sits beside it in `skills/vamp/find.md`. It reads
  the thread with the connectors, then drives `vamp search` (JSON the skill reads; its field
  names are written out in the skill) and `vamp open`. `vamp search` reads every
  transcript under `~/.claude/projects/*/` on each run, about 3 s for 0.9 GB, and skips
  sessions that ran `/vamp find` or the older `/park-find` (`FIND_MARKS`), since those hold
  every term searched.

## The device

- USB network address `10.0.4.20`, HTTP API, unauthenticated: draw to it and store only
  the one panel image.
- Firmware 1.4.1 (device API 27.15.0) since 2026-11-20, newer than `busylib` targets, so
  the client keeps its default version check. Updates go in by hand as a `.tgz` from the
  firmware's GitHub releases, through http://10.0.4.20 → Firmware → Update from file; the
  Bar's Wi-Fi is off, so it never updates itself. After an update, rerun the checks listed
  in the plan before trusting the panel.
- Buttons, wheel and switch (`lib/busybar/controls.py`, a thread on `/api/status/ws`): 1.4.1
  reports every press, wheel step and switch move in every switch position, while the Bar's
  own screens also act on them (Start in BUSY starts its own 15-minute timer; APPS and
  SETTINGS scroll). Only CUSTOM leaves them alone, so the daemon acts only there: Start
  sweeps, a wheel press focuses, Back cancels (with no countdown running, in a call, it ends
  that call early: `~/.busybar/left-call.json`, and the next call still counts), a turn steps
  through the calls, focus and day views, which return to the queue 15 s after the last
  turn. The switch is reported only when it moves, so the daemon takes it to be on CUSTOM until then. In CUSTOM, Back also
  swaps our drawing for the Bar's default screen; the daemon redraws at once and again
  after the press. Outside CUSTOM draws fail with "Not drawn due to low priority", logged once.
- A frame is one PNG asset plus one image element. On 1.0.2 uploads closer than 150 ms
  failed with HTTP 500; on 1.4.1 they do not, but the gap stays to pace one-shots and
  `device.py` still retries once.

## Handle as opaque

Check that these exist; leave their contents unread and unprinted:
`~/.config/js-tooling/oauth-client.json`, `~/.config/js-tooling/calendar-token.json`,
`~/.local/state/cmux/socket-control-password`, and `socketPassword` in
`~/.config/cmux/cmux.json`.

Show the owner the exact content before writing a launchd plist, `~/.claude/CLAUDE.md`, or
`~/.config/cmux/cmux.json`.
