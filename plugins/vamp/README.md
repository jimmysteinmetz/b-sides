# vamp

A desk panel for people who run several Claude Code sessions at once. A Busy Bar on your desk shows one small pixel character per session that is waiting on you, the minutes each one needs (from the session's handoff block), and how long until your next call. A green block marks the session to open first: the first one that fits before the clock runs out. The same queue lives in a terminal view in cmux, and `/vamp` in Claude Code parks a session for later and finds it again from a Slack, Gmail or Jira link.

It is built for one desk (macOS, cmux, a Busy Bar on USB), so expect to adapt it.

## What you need

- macOS, [uv](https://docs.astral.sh/uv/), Claude Code and cmux.
- A Busy Bar connected over USB.
- For the call clock: a Google Cloud Desktop OAuth client with the Calendar API enabled.
- Optional: a GCP project with Vertex AI for `vamp brief`, and a Cloud Storage bucket for end-of-day close-outs.

## Install

From a clone of this repo:

```
uv tool install ./plugins/vamp
```

That puts `vamp` on your PATH. Then:

1. Save the OAuth client JSON as `~/.config/js-tooling/oauth-client.json` and run `vamp calendar-login`.
2. Set `"socketControlMode": "allowAll"` in `~/.config/cmux/cmux.json`, so a background job can read cmux.
3. Run the panel as a launchd job with `KeepAlive`, working directory `~/.busybar`, started through uv so it inherits uv's Local Network permission (started as plain Python, every request to the Bar fails with "No route to host"):

   ```
   uv run --offline --no-project --python ~/.local/share/uv/tools/busybar-desk/bin/python -m tools.bar daemon
   ```

4. For the `/vamp` skill, link `skills/vamp` into `~/.claude/skills/vamp`, or install the plugin with `/plugin install vamp@b-sides`.

`vamp --help` lists the verbs. [CLAUDE.md](CLAUDE.md) explains how the pieces fit together and why.

## Teach Claude the handoff block

The minutes above each character, the deadline tags in the queue, and the "needs you" line all come from a short block that Claude ends its turns with. Claude only writes it if your `~/.claude/CLAUDE.md` asks for it, so paste this in:

```
## Handoff block
When my prompt ends with a line starting "check:", treat it as the acceptance
question for that turn. When you finish a turn in which you did work, or you
stop to wait on me, end the message with exactly:

-- handoff --
Goal: <one line: what this session is for>
Check: <my check restated, the answer, and how you verified it; omit if I gave none>
Needs you: <the specific decision or action I owe, or "review only", or "nothing">
Time: <my hands-on minutes for that: 2m, 5m, 10m, 20m, 30m or 60m; omit if I owe nothing>
Due: <YYYY-MM-DD; only if I stated a deadline in this session, otherwise omit>

Time is my attention only, never your run time: reading this block and the
output I need, deciding, and anything I have to run or click myself. Round up.
Never infer a Due date; write one only when I have said when it is needed.
Plain text, no markdown. Subagents do not add it. Skip it for short
conversational answers.
```

Without it, waiting sessions still show up, but with no minutes, except for questions and plan approvals, which get a default estimate. `lib/handoff.py` parses the block, so if you change the field names, change them there too.

## Settings

| Variable | Used by | What it is |
| --- | --- | --- |
| `BUSYBAR_GCP_PROJECT` | `vamp brief` | The GCP project billed for the Gemini call that writes the morning brief. |
| `BUSYBAR_CLOSEOUT_BUCKET` | `vamp eod` | The bucket the close-out is copied to. Unset, the close-out stays local only. |

Set them in your shell profile. The panel itself needs neither.

## Make your own cast

The repo ships two generic casts, BOTS and CRITTERS, that take turns one day each. To use your own, write `~/.busybar/characters.json`. It replaces the built-in casts and stays on your machine:

```json
{
  "ROBOTS": {
    "BLIP": [
      "...S...",
      "..SSS..",
      ".BBBBB.",
      ".BEBEB.",
      ".BBBBB.",
      "SBBBBBS",
      ".B...B.",
      ".S...S."
    ]
  }
}
```

Each top-level key is a theme, and themes rotate daily in the order you write them. Each character is 8 rows of 7, drawn feet-down. A `.` is transparent, and every other letter is a colour from `PALETTE` in `lib/busybar/sprites.py`: `R` red, `B` blue, `V` purple, `T` tan, `F` skin, `N` brown, `n` dark brown, `E` near-black, `S` steel, `s` dark steel, `C` cyan, `P` pink, `Y` gold, `W` white, `G` green. Give a theme at least four characters so a full row has no repeats. Names show on the cmux sidebar pill, so a short name works best.

A figure with the wrong size or an unknown colour stops the panel at startup with the reason in `~/.busybar/daemon.log`. Running `uv run pytest` in this folder checks your file too. Restart the daemon to pick up changes.

Characters from someone else's films or games are fine on your own desk, but keep them in your own file rather than sending them back here.

## Develop

```
cd plugins/vamp
uv run pytest
uv run ruff check .
```

After a change, `uv tool install --reinstall .` and restart the launchd job.
