"""Thin wrappers over the cmux CLI.

Everything here reads state except jump(), which moves the owner's focus,
set_status() / clear_status(), which add or remove one sidebar pill, close_tab(), which
the close-out uses once the owner confirms, and new_workspace(), which opens the session he
picked in the finder.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from typing import Any

# Feed item kinds where the agent is blocked until the owner answers.
ASK_KINDS = frozenset({"question", "permissionRequest", "exitPlan"})


class CmuxError(RuntimeError):
    """cmux is missing, not running, or returned something unusable."""


@dataclass(frozen=True)
class ClaudeSurface:
    """A cmux terminal tab bound to a Claude Code session."""

    workspace_ref: str
    surface_ref: str
    title: str
    session_id: str


def _run(args: list[str]) -> str:
    try:
        proc = subprocess.run(
            ["cmux", *args], capture_output=True, text=True, timeout=15, check=False
        )
    except FileNotFoundError as exc:
        raise CmuxError("cmux not found on PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise CmuxError(f"cmux {args[0]} timed out") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip().splitlines()
        if not detail:
            raise CmuxError(f"cmux {args[0]} exited {proc.returncode}")
        raise CmuxError(detail[0].removeprefix("Error: "))
    return proc.stdout


def _json(args: list[str]) -> Any:
    out = _run(args)
    try:
        return json.loads(out)
    except json.JSONDecodeError as exc:
        raise CmuxError(f"cmux {' '.join(args[:2])} returned non-JSON output") from exc


def _rpc(method: str, params: dict[str, Any] | None = None) -> Any:
    return _json(["rpc", method, *([json.dumps(params)] if params else [])])


def workspace_refs() -> list[str]:
    """Every workspace ref across all windows."""
    tree = _json(["--json", "tree", "--all"])
    return [ws["ref"] for win in tree.get("windows", []) for ws in win.get("workspaces", [])]


def claude_surfaces(workspace_ref: str) -> list[ClaudeSurface]:
    """Terminal tabs in a workspace whose resume binding names a Claude session."""
    data = _rpc("surface.list", {"workspace_id": workspace_ref})
    # surface.list silently falls back to the caller's workspace for an unknown ref.
    if data.get("workspace_ref") != workspace_ref:
        return []
    found = []
    for surface in data.get("surfaces", []):
        binding = surface.get("resume_binding") or {}
        if binding.get("kind") == "claude" and binding.get("checkpoint_id"):
            found.append(
                ClaudeSurface(
                    workspace_ref=workspace_ref,
                    surface_ref=surface["ref"],
                    title=surface.get("title") or "",
                    session_id=binding["checkpoint_id"],
                )
            )
    return found


def pending_ask_sessions() -> set[str]:
    """Claude session ids with a feed question/permission/plan prompt still pending.

    cmux's PermissionRequest hook holds the agent for up to 125s waiting on a Feed reply;
    during that window Claude's own session status still reads "busy".
    """
    items = _rpc("feed.list").get("items", [])
    return {
        item["workstream_id"].removeprefix("claude-")
        for item in items
        if item.get("status") == "pending"
        and item.get("kind") in ASK_KINDS
        and str(item.get("workstream_id", "")).startswith("claude-")
    }


def flagged_surfaces() -> set[str]:
    """Refs of tabs cmux is still flagging for the owner.

    cmux keeps one notification per tab and marks it read once the tab is focused. An
    unread one means the owner has not looked yet. One with the subtitle "Waiting" is
    Claude's "waiting for your input" alert, sent a minute after a turn ends unanswered;
    cmux shows that tab as "Needs input" until the session runs again, read or not.
    """
    items = _rpc("notification.list").get("notifications", [])
    return {
        n["surface_ref"]
        for n in items
        if n.get("surface_ref") and (not n.get("is_read") or n.get("subtitle") == "Waiting")
    }


def set_status(workspace_ref: str, key: str, value: str, color: str) -> None:
    """Show a pill on a workspace's sidebar row. `key` names the tool that owns the pill."""
    _run(
        ["set-status", key, value, "--workspace", workspace_ref]
        + ["--color", color, "--icon", "person.fill"]
    )


def clear_status(workspace_ref: str, key: str) -> None:
    """Remove the pill `key` from a workspace's sidebar row."""
    _run(["clear-status", key, "--workspace", workspace_ref])


def jump(workspace_ref: str, surface_ref: str) -> None:
    """Switch cmux to the workspace, then focus the tab. Changes the owner's screen."""
    _run(["select-workspace", "--workspace", workspace_ref])
    _run(["focus-panel", "--panel", surface_ref, "--workspace", workspace_ref])


def new_workspace(cwd: str, command: str, name: str | None = None, focus: bool = True) -> None:
    """Open a workspace running `command` in `cwd`, switching to it when `focus`. The finder
    uses it to open the session he picked; the purge opens one behind itself."""
    named = ["--name", name] if name else []
    _run(
        ["new-workspace", "--cwd", cwd, "--command", command, "--focus", str(focus).lower(), *named]
    )


def close_tab(workspace_ref: str, surface_ref: str) -> None:
    """Close a tab and end the session running in it. Names the tab explicitly: without
    --surface cmux closes the caller's own tab. cmux will not close a workspace's last tab,
    so a tab alone in its workspace takes the workspace with it."""
    if not surface_ref:
        raise CmuxError("no tab to close")
    try:
        _run(["close-surface", "--surface", surface_ref, "--workspace", workspace_ref, "--force"])
    except CmuxError as exc:
        if "last surface" not in str(exc):
            raise
        _run(["workspace", "close", "--workspace", workspace_ref, "--force"])
