from __future__ import annotations

import pytest

from lib import cmux


def test_close_tab_closes_the_workspace_when_the_tab_is_its_last(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[list[str]] = []

    def run(args: list[str]) -> str:
        calls.append(args)
        if args[0] == "close-surface":
            raise cmux.CmuxError("invalid_state: Cannot close the last surface")
        return "OK"

    monkeypatch.setattr(cmux, "_run", run)
    cmux.close_tab("workspace:7", "surface:9")
    assert calls[1] == ["workspace", "close", "--workspace", "workspace:7", "--force"]


def test_close_tab_passes_other_errors_on(monkeypatch: pytest.MonkeyPatch) -> None:
    def run(args: list[str]) -> str:
        raise cmux.CmuxError("not_found: no such surface")

    monkeypatch.setattr(cmux, "_run", run)
    with pytest.raises(cmux.CmuxError, match="not_found"):
        cmux.close_tab("workspace:7", "surface:9")
