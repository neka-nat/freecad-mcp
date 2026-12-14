"""Opt-in integration check using the FreeCAD document and transaction APIs."""
import json
import os
from pathlib import Path

import pytest

from freecad_mcp.headless import run_headless

COMMAND = json.loads(os.environ.get("FREECAD_TEST_COMMAND", "null"))


@pytest.mark.skipif(COMMAND is None, reason="set FREECAD_TEST_COMMAND to a JSON argv")
def test_native_spatial_comment_integrity() -> None:
    root = Path(__file__).resolve().parents[1]
    scenario = root / "tests/native/spatial_comments_scenario.py"
    code = f"import runpy; runpy.run_path({str(scenario)!r})"
    result = run_headless(code, 60, COMMAND)
    assert result["success"], result
    assert "SPATIAL_COMMENTS_OK" in result["output"]
