"""Persistence of MCP RPC server settings under FreeCAD's user app data dir."""

import json
import os
import tempfile
from typing import Any

import FreeCAD


_SETTINGS_FILENAME = "freecad_mcp_settings.json"

_DEFAULT_SETTINGS = {
    "remote_enabled": False,
    "allowed_ips": "127.0.0.1",
    "auto_start_rpc": False,
    "auth_token": "",  # empty = authentication disabled
    "restricted_mode": False,
    "project_roots": [],
}


def _get_settings_path():
    return os.path.join(FreeCAD.getUserAppDataDir(), _SETTINGS_FILENAME)


def load_settings():
    path = _get_settings_path()
    if os.path.exists(path):
        try:
            with open(path, "r") as f:
                settings = json.load(f)
            if not isinstance(settings, dict):
                raise ValueError("MCP settings must be a JSON object")
            for key, value in _DEFAULT_SETTINGS.items():
                if key not in settings:
                    settings[key] = value
            return settings
        except Exception as e:
            FreeCAD.Console.PrintWarning(f"Failed to load MCP settings: {e}\n")
            # Never silently discard an owner's access policy on corruption.
            raise ValueError("Cannot load MCP settings; repair the settings file before starting RPC") from e
    return dict(_DEFAULT_SETTINGS)


def save_settings(settings: dict[str, Any]) -> None:
    """Persist atomically; callers must report a write failure as a failure."""
    path = _get_settings_path()
    temporary = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=os.path.dirname(path), delete=False) as stream:
            temporary = stream.name
            json.dump(settings, stream, indent=2)
        os.replace(temporary, path)
    finally:
        if temporary is not None and os.path.exists(temporary):
            os.unlink(temporary)
