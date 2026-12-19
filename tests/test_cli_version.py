"""CLI --version flag (issue #202)."""

import sys

import pytest

from freecad_mcp.server import main
from freecad_mcp.version import __version__


def test_version_flag_prints_version_and_exits(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["freecad-mcp", "--version"])

    with pytest.raises(SystemExit) as excinfo:
        main()

    assert excinfo.value.code == 0
    assert capsys.readouterr().out.strip() == f"freecad-mcp {__version__}"
