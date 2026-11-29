"""Native rollback verification, including untracked changes."""
import json
import os
from pathlib import Path

import pytest

from freecad_mcp.headless import run_headless

COMMAND = json.loads(os.environ.get("FREECAD_TEST_COMMAND", "null"))


@pytest.mark.skipif(COMMAND is None, reason="set FREECAD_TEST_COMMAND to a JSON argv")
def test_native_rollback_outcomes() -> None:
    root = Path(__file__).resolve().parents[1]
    scenario = root / "tests/native/rollback_scenario.py"
    code = (f"import runpy; runpy.run_path({str(scenario)!r}, init_globals="
            f"{{'ADDON_PATH': {str(root / 'addon/FreeCADMCP')!r}}})")
    result = run_headless(code, 60, COMMAND)
    assert result["success"], result
    assert "NATIVE_ROLLBACK_OUTCOMES_OK" in result["output"]
