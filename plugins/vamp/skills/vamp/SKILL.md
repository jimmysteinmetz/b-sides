---
name: vamp
description: Jimmy's Busy Bar desk in Claude - /vamp park parks this session, /vamp find <link> finds the session behind a message, and every other verb runs the vamp command (queue, morning, brief, list, purge, show, open, done, focus, sweep...).
disable-model-invocation: true
argument-hint: "[park [#tag ...] | find <link or text> | morning | brief | list | show <name> | open <name> | gator | done <name> | purge | archived | unarchive <name> | focus [min] | sweep [min] | cancel | line [text]]"
---

# vamp

`vamp` is one command over the Busy Bar desk tools (from the busybar-desk package), and this
skill takes the same verbs in Claude. The first word of the arguments is the verb; the rest
belong to it.

Arguments: $ARGUMENTS

| Verb | What to do |
|---|---|
| `park` | Read `park.md` beside this file and follow it. Where it says `$ARGUMENTS`, use the words after `park`: Jimmy's own tags, or none. |
| `find` | Read `find.md` beside this file and follow it. Where it says `$ARGUMENTS`, use the words after `find`. |
| none | Run `vamp` and show what it prints: the queue, once. |
| `eod` | Run nothing. It reads single keys, so reply in one line: run `vamp eod` in a cmux terminal. |
| `purge` | Run `vamp purge` and show what it prints. It opens the purge in his browser, where he does it himself; do not purge anything for him. |
| `resume` | Run nothing. It starts Claude in the current terminal; reply in one line that `vamp open <name>` opens it in a new workspace from here, or `vamp resume <name>` works in a terminal. |
| anything else | Run `vamp <verb> <rest>` and show what it prints, as is. On an unknown verb, run `vamp --help` and show that. |

Show command output in a code block, without commentary unless it reports an error.
