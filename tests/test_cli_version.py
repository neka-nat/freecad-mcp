"""CLI --version flag (issue #202)."""

from importlib.metadata import version
import sys

import pytest

from freecad_mcp.server import main


def test_version_flag_prints_version_and_exits(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(sys, "argv", ["freecad-mcp", "--version"])

    with pytest.raises(SystemExit) as excinfo:
        main()

    assert excinfo.value.code == 0
    captured = capsys.readouterr()
    assert captured.out == f"freecad-mcp {version('freecad-mcp')}\n"
    assert captured.err == ""
