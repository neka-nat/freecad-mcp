"""Owner-configured restrictions for typed CAD operations.

This narrows the RPC interface. It is not an OS sandbox for FreeCAD or addons.
"""
from dataclasses import dataclass, field
import json
import math
import os
from pathlib import Path
import re
from typing import Any

PRIMITIVES = {
    "Part::Box": {"Length", "Width", "Height"},
    "Part::Cylinder": {"Radius", "Height", "Angle"},
    "Part::Cone": {"Radius1", "Radius2", "Height", "Angle"},
    "Part::Sphere": {"Radius", "Angle1", "Angle2", "Angle3"},
    "Part::Torus": {"Radius1", "Radius2", "Angle1", "Angle2", "Angle3"},
}
BLOCKED_METHODS = {
    "execute_code", "execute_code_async", "run_fem_analysis",
    "reload_document", "insert_part_from_library", "get_parts_list", "get_async_status",
    "create_spatial_comment", "list_spatial_comments", "update_spatial_comment",
    "delete_spatial_comment", "confirm_spatial_comment_resolution", "get_current_selection_anchor",
}
SCOPED_METHODS = {
    "ping", "get_rpc_status", "get_task_status", "list_documents",
    "create_document", "create_object", "edit_object", "delete_object",
    "get_objects", "get_object", "get_active_screenshot",
}


def denied(message: str) -> dict[str, Any]:
    return {"success": False, "code": "RESTRICTED_MODE", "mutation_outcome": "not_started",
            "error": message}


def _number(value: Any) -> None:
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or abs(value) > 1e6 or not math.isfinite(value)):
        raise PermissionError("Restricted properties require finite numbers within +/- 1,000,000")


def _vector(value: Any) -> None:
    if not isinstance(value, dict) or set(value) - {"x", "y", "z"}:
        raise PermissionError("A vector must contain only x, y and z")
    for item in value.values():
        _number(item)


@dataclass
class AccessPolicy:
    restricted: bool = False
    roots: tuple[Path, ...] = ()
    created: list[Any] = field(default_factory=list, repr=False)

    @classmethod
    def from_settings(cls, settings: dict[str, Any]) -> "AccessPolicy":
        enabled = settings.get("restricted_mode", False)
        override = os.environ.get("FREECAD_MCP_RESTRICTED")
        if override is not None:
            if override not in {"0", "1"}:
                raise ValueError("FREECAD_MCP_RESTRICTED must be 0 or 1")
            enabled = override == "1"
        if not isinstance(enabled, bool):
            raise ValueError("restricted_mode must be a boolean")
        roots = settings.get("project_roots", [])
        if "FREECAD_MCP_PROJECT_ROOTS" in os.environ:
            roots = json.loads(os.environ["FREECAD_MCP_PROJECT_ROOTS"])
        if not isinstance(roots, list) or any(not isinstance(p, str) for p in roots):
            raise ValueError("project_roots must be a list of absolute directory paths")
        resolved = []
        if enabled:
            for value in roots:
                path = Path(value).expanduser()
                if not path.is_absolute():
                    raise ValueError("project_roots must be absolute")
                path = path.resolve(strict=True)
                if not path.is_dir():
                    raise ValueError("project_roots entries must be directories")
                resolved.append(path)
        return cls(enabled, tuple(resolved))

    def status(self) -> dict[str, Any]:
        return {"mode": "restricted" if self.restricted else "trusted",
                "policy_version": 1, "project_roots": [str(p) for p in self.roots]}

    def require_document(self, doc: Any) -> None:
        if not self.restricted:
            return
        filename = getattr(doc, "FileName", "")
        if not filename:
            if any(doc is created for created in self.created):
                return
            raise PermissionError("Unsaved document was not created by this restricted listener")
        try:
            path = Path(filename).resolve(strict=True)
        except (OSError, ValueError) as exc:
            raise PermissionError("Document path cannot be verified") from exc
        if not any(path.is_relative_to(root) for root in self.roots):
            raise PermissionError("Document is outside the configured project_roots")

    def can_access(self, doc: Any) -> bool:
        try:
            self.require_document(doc)
            return True
        except (OSError, ValueError, PermissionError):
            return False

    def require_mutable(self, doc: Any) -> None:
        self.require_document(doc)
        if not self.restricted:
            return
        for obj in doc.Objects:
            if (obj.TypeId not in PRIMITIVES or getattr(obj, "Proxy", None) is not None
                    or getattr(getattr(obj, "ViewObject", None), "Proxy", None) is not None
                    or getattr(obj, "ExpressionEngine", ())):
                raise PermissionError("Restricted edits require a document containing only native primitives without expressions")

    def validate_name(self, name: Any) -> None:
        if self.restricted and (not isinstance(name, str) or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,99}", name) is None):
            raise PermissionError("Restricted names must be simple identifiers of at most 100 characters")

    def validate_properties(self, type_id: str, properties: Any) -> None:
        if not self.restricted:
            return
        if not isinstance(type_id, str) or type_id not in PRIMITIVES or not isinstance(properties, dict):
            raise PermissionError("Restricted mode supports only native Box, Cylinder, Cone, Sphere and Torus")
        for prop, value in properties.items():
            if prop in PRIMITIVES[type_id]:
                _number(value)
                if not prop.startswith("Angle") and value < 0:
                    raise PermissionError("Dimensions must not be negative")
            elif prop == "Label":
                if not isinstance(value, str) or len(value) > 200:
                    raise PermissionError("Label must be a string of at most 200 characters")
            elif prop == "Placement":
                if not isinstance(value, dict) or set(value) - {"Base", "Rotation"}:
                    raise PermissionError("Placement accepts only Base and Rotation")
                if "Base" in value:
                    _vector(value["Base"])
                if "Rotation" in value:
                    rot = value["Rotation"]
                    if not isinstance(rot, dict) or set(rot) - {"Axis", "Angle"}:
                        raise PermissionError("Rotation accepts only Axis and Angle")
                    if "Axis" in rot:
                        _vector(rot["Axis"])
                    if "Angle" in rot:
                        _number(rot["Angle"])
            else:
                raise PermissionError(f"Property {prop!r} is unavailable in restricted mode")
