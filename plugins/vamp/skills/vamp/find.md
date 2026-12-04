# Find

Jimmy got a message about some piece of work and wants the session that did it. Many sessions
sound alike: an email about a project's main table is usually about the session that *wrote*
the script behind it, not the five later ones that only queried the table. Your job is to tell
those apart, show him the few that could be it with a best guess, and open the one he picks.

What he is asking about: $ARGUMENTS

This skill only reads. Never reply to the thread, comment, or change anything in a connector.

## Steps

1. **Read the thread.** Work out what it is about, who sent it and what they want.
   - Gmail link: the id in a `mail.google.com` URL is a web id the connector does not take.
     Find the thread with `search_threads` (subject, sender, a phrase), then `get_thread`.
   - Slack permalink: `slack_read_thread` with the channel id and timestamp from the link.
   - Jira key or link: the Atlassian connector's `getJiraIssue`.
   - Drive or Docs link: read it with the Drive or Docs connector.
   - Pasted text or a description: use it as given.
   Note the thread the way `/vamp park` records it, for wake matching: `gmail:<thread id>` (the id
   `get_thread` returns), `slack:<permalink>`, `jira:<KEY-123>` or `pr:<url>`. A reply or a
   calendar invite often starts a new thread off an older one; note the older one too, since a
   parked session waits on the thread it knew. Done when you can say in one sentence what the
   sender wants.

2. **Pick terms**: 3 to 10 strings the session that did the work would itself have written.
   Good: table, dataset, file, model, repo and branch names; Jira keys and PR numbers; client
   and product names; the sender's name; an unusual phrase. Useless: words every session uses
   (BigQuery, pipeline, table, dashboard, report). Add the bare thread id, so a session that
   replied in the thread counts. Matching ignores case and finds substrings.

3. **Search.** Run `vamp search --thread <ref> <term> <term> ...`, quoting terms with spaces,
   with one `--thread` per thread from step 1 (none when there is none). It prints JSON: `matched`, then `sessions` best first,
   each with `score`, `title`, `cwd`, `last_active`, `goals`, `wrote` (files), `parked` (its
   name on the park list), `parked_line`, `wake`, `open_tab`, and `evidence`:
   - `wake_thread`: a parked session waiting on one of those threads. Almost always the one.
   - `wrote`: terms found in what the session wrote: files, messages it sent, things it changed,
     commits, its park record.
   - `mentioned`: terms that only appear somewhere in its transcript.
   Rare terms weigh more than common ones. When nothing matches, try different terms once.
   Done when you have candidates, or two empty searches (then go to step 7).

4. **Judge.** Read beyond the score. For a parked session, `vamp show <name>` prints its brief.
   For the others, the title, goals and files written usually settle it. Keep about three:
   fewer when one clearly stands out, never more than four. Choose a best guess and a reason
   from the evidence: waiting on this thread, then wrote what the thread is about, then only
   mentioned it; recency breaks a tie.

5. **Show** each candidate as:

   ```
   1. <title>   parked as <name> | open in tab "<tab>" | closed  ·  last run <n> days ago
      <two lines: what it did, and where it stopped or what it waits on>
      Wrote: <three or four file names, or what it sent or changed>
   ```

   Then one line: `Best guess: 1, because <the evidence>.`

6. **Ask and open.** One AskUserQuestion call with two questions:
   - which session: the candidates by title (best guess first, marked Recommended) and
     "None of these";
   - how to open it: Continue (Recommended): pick up the session as it was, switching to its
     tab when it is open; Fork: branch a copy, the original stays as it was; Compact and
     restart: a fresh session from its restart brief when parked, otherwise a compacted copy.
   Then run `vamp open <park name, or the session id when not parked>`, adding `--fork` or
   `--fresh`. It opens a new cmux workspace in the session's folder and switches to it.
   Report what it printed in one line. Done.

7. **None of these.** Ask what to widen (AskUserQuestion, multiSelect): more sessions (`vamp
   search --limit 15`, with new terms if the thread suggests them), Gmail (related threads, the
   sender's other mail), Slack, Drive, other connectors. Search what he picks, read what you
   find, and go back to step 3 with sharper terms. When still no session fits, write a brief
   for a fresh session: what the sender wants, who they are, what you found (repos, files,
   docs, threads, people, Jira keys), and what is still unknown. Ask which folder to start
   in, suggesting the repo the evidence points to, then pipe the brief to
   `vamp open --cwd <folder>` with a quoted heredoc.
