"""`vamp`: the one command for the Busy Bar desk tools. Its verbs are the commands of `queue`,
`park` and `bar`, mounted here under one name; the `/vamp` skill takes the same verbs in Claude.
`queue`, `park` and `bar` stay installed as aliases until the 2026-12-16 retro."""

from __future__ import annotations

import copy
import sys
from datetime import datetime
from pathlib import Path

import click

# Allow imports from repo root
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib import park as parked
from tools import agent_queue, bar, page, park

LOOSE = {"ignore_unknown_options": True, "allow_extra_args": True}


def _terminal(verb: str) -> None:
    """Close-out and purge read single keys, so they need a terminal, not a Claude turn."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise click.ClickException(f"`vamp {verb}` reads keys: run it in a cmux terminal.")


@click.group(invoke_without_command=True)
@click.option("--once", is_flag=True, help="Print the queue and exit without reading keys.")
@click.pass_context
def cli(ctx: click.Context, once: bool) -> None:
    """The Busy Bar desk. With no verb: the sessions waiting on you, and a key to jump to one.
    In Claude, /vamp takes the same verbs."""
    if ctx.invoked_subcommand is None:
        ctx.invoke(agent_queue.cli, once=once)


@cli.command()
def eod() -> None:
    """Close out the day: a next step, finished or park for every session."""
    _terminal("eod")
    agent_queue.close_out()


@cli.command()
@click.option("--keys", is_flag=True, help="The older purge: one key per item, in a terminal.")
def purge(keys: bool) -> None:
    """Purge the park list in the browser: keep, done, drop, archive, open, do it, ticket."""
    if keys:  # until two real purges have gone through the page (2026-12-22)
        _terminal("purge --keys")
        agent_queue.purge()
    else:
        click.echo(page.visit("#purge"))


@cli.command("list")
@click.pass_context
def list_page(ctx: click.Context) -> None:
    """Open the park list in the browser; piped, or run by Claude, print it instead."""
    if sys.stdout.isatty():
        click.echo(page.visit())
    else:
        ctx.invoke(park.list_cmd)


@cli.command()
@click.pass_context
def morning(ctx: click.Context) -> None:
    """Review the last close-out, then the park list's soon items."""
    ctx.invoke(agent_queue.cli, show_morning=True)


@cli.command()
@click.pass_context
def brief(ctx: click.Context) -> None:
    """Write up the day for reading: today's calendar plus the morning review."""
    ctx.invoke(agent_queue.cli, show_brief=True)


@cli.command()
def gator() -> None:
    """Say what the alligator on the Bar is up for, then open it and clear it, as Start does."""
    if up := parked.gators(parked.load()):
        woke = up[0]["woke"]
        click.echo(f"{up[0]['id']} ({woke['trigger']}): {woke['why']}")
    click.echo(bar.answer_gator(True, datetime.now().astimezone()))


@cli.command("park", context_settings=LOOSE)
def park_here() -> None:
    """Park a session so its tab can close. Claude only: /vamp park [#tag ...]."""
    raise click.ClickException("Parking needs Claude: type /vamp park in the session to park.")


@cli.command("find", context_settings=LOOSE)
def find_session() -> None:
    """Find the session behind an email, Slack thread or ticket. Claude only: /vamp find."""
    raise click.ClickException("Finding needs Claude: type /vamp find <link or text> in Claude.")


# (verb, group it comes from, its name there)
VERBS = [
    ("show", park.cli, "show"),
    ("open", park.cli, "open"),
    ("resume", park.cli, "resume"),
    ("done", park.cli, "done"),
    ("archived", park.cli, "archived"),
    ("unarchive", park.cli, "unarchive"),
    ("goal", park.cli, "goal"),
    ("board", park.cli, "board"),
    ("sweep", bar.cli, "sweep"),
    ("focus", bar.cli, "focus"),
    ("cancel", bar.cli, "cancel"),
    ("line", bar.cli, "focus-line"),
]
# Run by the skills, launchd or development, so left out of --help.
PLUMBING = [
    ("facts", park.cli, "facts"),
    ("record", park.cli, "record"),
    ("search", park.cli, "find"),
    ("wake", park.cli, "wake"),
    ("check", park.cli, "check"),
    ("daemon", bar.cli, "daemon"),
    ("calendar-login", bar.cli, "calendar-login"),
    ("preview", bar.cli, "preview"),
    ("panel", bar.cli, "show"),
    ("push", bar.cli, "push"),
]
for verb, group, name in VERBS:
    cli.add_command(group.commands[name], verb)
for verb, group, name in PLUMBING:
    hidden = copy.copy(group.commands[name])  # a copy, so the alias keeps it in its own --help
    hidden.hidden = True
    cli.add_command(hidden, verb)


if __name__ == "__main__":
    cli()
