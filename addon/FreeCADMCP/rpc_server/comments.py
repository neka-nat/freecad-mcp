"""Validate spatial comments and synchronize their FreeCAD markers on the GUI thread."""

from __future__ import annotations

import math
import re
import uuid
from contextlib import nullcontext
from datetime import datetime, timezone
from typing import Any

import FreeCAD
import FreeCADGui

from rpc_server.comment_store import (
    load_comment_store as _read_store,
    published_comments,
    save_comment_store,
    sidecar_path_for_doc,
)

ALLOWED_KINDS = {"edit_request", "approval"}
ALLOWED_STATUSES = {"open", "resolution_proposed", "resolved"}
ALLOWED_ANCHOR_TYPES = {"point", "object", "subelement"}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _validate_kind_status(kind: str, status: str) -> None:
    if kind not in ALLOWED_KINDS:
        raise ValueError(f"Invalid comment kind: {kind!r}")
    if status not in ALLOWED_STATUSES:
        raise ValueError(f"Invalid comment status: {status!r}")


def _validate_anchor(anchor: dict[str, Any]) -> None:
    if not isinstance(anchor, dict):
        raise ValueError("Comment anchor must be an object.")
    anchor_type = anchor.get("type", "point")
    if anchor_type not in ALLOWED_ANCHOR_TYPES:
        raise ValueError(f"Invalid anchor type: {anchor_type!r}")
    subelement = anchor.get("subelement")
    if anchor_type != "point" or subelement:
        if not isinstance(anchor.get("object_name"), str) or not anchor["object_name"].strip():
            raise ValueError("An object or subelement anchor requires object_name.")
    if anchor_type == "subelement" or subelement:
        if not isinstance(subelement, str) or not re.fullmatch(r"(Face|Edge|Vertex)[1-9][0-9]*", subelement):
            raise ValueError("Select a face, edge, or vertex such as Face1, Edge2, or Vertex3.")
    if anchor.get("position") is not None:
        _validate_position(anchor["position"])


def _validate_position(position: Any) -> None:
    if not isinstance(position, dict) or any(
        type(position.get(axis)) not in (int, float) or not math.isfinite(position[axis])
        for axis in "xyz"
    ):
        raise ValueError("A comment position requires finite numeric x, y and z coordinates.")


def _validate_store(store: dict[str, Any]) -> None:
    ids: set[str] = set()
    for item in store["comments"]:
        if not isinstance(item, dict):
            raise ValueError("Invalid comment record.")
        key = item.get("id")
        if not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", key) or key in ids:
            raise ValueError("Each comment requires a valid, unique id.")
        ids.add(key)
        if not isinstance(item.get("text"), str) or not item["text"].strip():
            raise ValueError("Comment text is required.")
        _validate_kind_status(item.get("kind"), item.get("status"))
        anchor = item.get("anchor")
        _validate_anchor(anchor)
        _validate_position(anchor.get("position"))


def _vec(value: Any) -> dict[str, float] | None:
    if value is None:
        return None
    return {"x": float(value.x), "y": float(value.y), "z": float(value.z)}


def _face_normal(face: Any) -> dict[str, float] | None:
    if not hasattr(face, "normalAt"):
        return None
    try:
        center = face.CenterOfMass
        u, v = face.Surface.parameter(center)
        return _vec(face.normalAt(u, v))
    except (AttributeError, TypeError, ValueError, RuntimeError):
        try:
            return _vec(face.normalAt(0, 0))
        except (AttributeError, TypeError, ValueError, RuntimeError):
            return None


def _edge_tangent(edge: Any) -> dict[str, float] | None:
    if not hasattr(edge, "tangentAt"):
        return None
    try:
        return _vec(edge.tangentAt(getattr(edge, "FirstParameter", 0)))
    except (AttributeError, TypeError, ValueError, RuntimeError):
        try:
            return _vec(edge.tangentAt(0))
        except (AttributeError, TypeError, ValueError, RuntimeError):
            return None


def _object_anchor_position(obj: Any) -> dict[str, float] | None:
    """Return a stable fallback marker position for object-level comments."""
    bound_box = getattr(getattr(obj, "Shape", None), "BoundBox", None)
    for candidate in (
        getattr(bound_box, "Center", None),
        getattr(getattr(obj, "Placement", None), "Base", None),
    ):
        if candidate is None:
            continue
        try:
            return _vec(candidate)
        except (AttributeError, TypeError, ValueError):
            continue
    return None


def build_geometry_signature(
    obj: Any,
    subelement: str | None,
    point: dict[str, float] | None,
) -> dict[str, Any]:
    signature = {
        "object_name": obj.Name,
        "object_label": getattr(obj, "Label", None),
        "object_type": getattr(obj, "TypeId", None),
        "subelement": subelement,
        "picked_point": point,
        "center": None,
        "normal": None,
        "tangent": None,
        "measure": None,
    }
    if not subelement:
        signature["center"] = _object_anchor_position(obj)
        return signature
    if not hasattr(obj, "Shape"):
        return signature

    try:
        element = obj.Shape.getElement(subelement)
        if subelement.startswith("Face"):
            signature["center"] = _vec(element.CenterOfMass)
            signature["normal"] = _face_normal(element)
            signature["measure"] = float(getattr(element, "Area", 0.0))
        elif subelement.startswith("Edge"):
            signature["center"] = _vec(element.CenterOfMass)
            signature["tangent"] = _edge_tangent(element)
            signature["measure"] = float(getattr(element, "Length", 0.0))
        elif subelement.startswith("Vertex"):
            signature["center"] = _vec(element.Point)
    except (AttributeError, TypeError, ValueError, RuntimeError) as e:
        signature["signature_error"] = str(e)
    return signature


def _enrich_anchor(doc: Any, anchor: dict[str, Any]) -> dict[str, Any]:
    _validate_anchor(anchor)
    anchor = dict(anchor)
    anchor.setdefault("type", "point")

    object_name = anchor.get("object_name")
    if not object_name:
        return anchor

    obj = doc.getObject(object_name)
    if obj is None:
        raise ValueError(f"Comment anchor object '{object_name}' not found.")

    signature = build_geometry_signature(
        obj, anchor.get("subelement"), anchor.get("position")
    )
    if anchor.get("subelement") and signature.get("center") is None:
        raise ValueError(f"Comment subelement {anchor['subelement']!r} not found on {object_name!r}.")
    anchor["geometry_signature"] = signature
    if anchor.get("position") is None:
        anchor["position"] = signature.get("center")
    if anchor.get("subelement"):
        anchor["type"] = "subelement"
    elif anchor.get("type") == "point":
        anchor["type"] = "object"
    return anchor


def anchor_from_selection(doc: Any) -> dict[str, Any]:
    selection = FreeCADGui.Selection.getSelectionEx(doc.Name)
    if not selection:
        raise ValueError(
            "Select an object, face, edge, vertex, or picked point before adding a comment."
        )

    selected = selection[0]
    obj = selected.Object
    subelement = selected.SubElementNames[0] if selected.SubElementNames else None
    point = None
    picked_points = getattr(selected, "PickedPoints", None) or []
    if picked_points:
        point = _vec(picked_points[0])

    signature = build_geometry_signature(obj, subelement, point)
    if point is None:
        point = signature.get("center")
    _validate_position(point)

    return {
        "type": "subelement" if subelement else "object",
        "object_name": obj.Name,
        "subelement": subelement,
        "position": point,
        "geometry_signature": signature,
    }


def load_comment_store(doc: Any) -> dict[str, Any]:
    try:
        store = _read_store(doc)
    except FileNotFoundError as exc:
        if any(marker_comment_id(obj) for obj in getattr(doc, "Objects", ())):
            raise ValueError(f"Restore the missing comment file at {sidecar_path_for_doc(doc)}.") from exc
        return {"version": 1, "document": doc.Name, "comments": []}
    _validate_store(store)
    return store


def _save_change(doc: Any, store: dict[str, Any], render: bool) -> None:
    _validate_store(store)
    if render:
        _apply_markers(doc, store, persist=True)
    else:
        save_comment_store(doc, store)


def create_comment(doc: Any, data: dict[str, Any], *, render: bool = False) -> dict[str, Any]:
    text = data.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Comment text is required.")
    if data.get("status", "open") != "open":
        raise ValueError("New comments must start open.")
    store = load_comment_store(doc)
    comment_id = data.get("id") or str(uuid.uuid4())
    thread_id = data.get("thread_id") or comment_id
    kind = data.get("kind", "edit_request")
    anchor = data.get("anchor")
    if anchor is None:
        anchor = anchor_from_selection(doc)
    anchor = _enrich_anchor(doc, anchor)

    comment = {
        "id": comment_id,
        "thread_id": thread_id,
        "text": text.strip(),
        "kind": kind,
        "status": "open",
        "author": data.get("author", "user"),
        "anchor": anchor,
        "created_at": now_iso(),
        "updated_at": now_iso(),
        "resolved_at": None,
        "resolution_note": None,
        "thumbnail_png_base64": data.get("thumbnail_png_base64"),
    }
    store["comments"].append(comment)
    _save_change(doc, store, render)
    return comment


def list_comments(
    doc: Any, filters: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    comments = load_comment_store(doc)["comments"]
    filters = filters or {}

    if filters.get("status"):
        comments = [c for c in comments if c.get("status") == filters["status"]]
    elif not filters.get("include_resolved", False):
        comments = [c for c in comments if c.get("status") != "resolved"]

    if filters.get("object_name"):
        comments = [
            c
            for c in comments
            if c.get("anchor", {}).get("object_name") == filters["object_name"]
        ]
    if filters.get("thread_id"):
        comments = [c for c in comments if c.get("thread_id") == filters["thread_id"]]
    return comments


def update_comment(
    doc: Any, comment_id: str, patch: dict[str, Any], *, render: bool = False
) -> dict[str, Any] | None:
    if patch.get("status") == "resolved":
        raise ValueError(
            "Final resolution must be confirmed through the FreeCAD UI command."
        )

    store = load_comment_store(doc)
    for comment in store.get("comments", []):
        if comment.get("id") == comment_id:
            if comment.get("status") == "resolved":
                raise ValueError("This comment has already been resolved.")
            kind = patch.get("kind", comment.get("kind", "edit_request"))
            status = patch.get("status", comment.get("status", "open"))
            _validate_kind_status(kind, status)
            for key in [
                "text",
                "kind",
                "status",
                "resolution_note",
                "thumbnail_png_base64",
            ]:
                if key in patch:
                    comment[key] = patch[key]
            comment["updated_at"] = now_iso()
            _save_change(doc, store, render)
            return comment
    return None


def confirm_comment_resolution(
    doc: Any,
    comment_id: str,
    resolution_note: str | None = None,
    *,
    render: bool = False,
) -> dict[str, Any] | None:
    store = load_comment_store(doc)
    for comment in store.get("comments", []):
        if comment.get("id") == comment_id:
            if comment.get("status") != "resolution_proposed":
                raise ValueError("A proposed resolution is required before confirming.")
            comment["status"] = "resolved"
            if resolution_note is not None:
                comment["resolution_note"] = resolution_note
            comment["resolved_at"] = now_iso()
            comment["updated_at"] = now_iso()
            _save_change(doc, store, render)
            return comment
    return None


def delete_comment(doc: Any, comment_id: str, *, render: bool = False) -> bool:
    store = load_comment_store(doc)
    before = len(store.get("comments", []))
    store["comments"] = [
        c for c in store.get("comments", []) if c.get("id") != comment_id
    ]
    if len(store["comments"]) == before:
        return False
    _save_change(doc, store, render)
    return True


def _detach_new_marker(obj: Any) -> None:
    """FreeCAD can insert a new object into the active Part or Body."""
    for parent in list(obj.InList):
        if obj in getattr(parent, "Group", ()):
            parent.removeObject(obj)


def _tag(obj: Any, key: str, value: str) -> None:
    obj.addProperty("App::PropertyString", key, "MCP", "Spatial comment ownership")
    setattr(obj, key, value)
    obj.setEditorMode(key, 1)


def _is_marker_group(obj: Any) -> bool:
    return (
        obj.TypeId == "App::DocumentObjectGroup"
        and getattr(obj, "MCPCommentGroup", None) == f"FreeCADMCP/1/{obj.Name}"
    )


def marker_comment_id(obj: Any) -> str | None:
    """A matching name, a copied property, or group membership alone is insufficient."""
    if getattr(obj, "TypeId", None) != "App::Annotation" or not getattr(obj, "MCPCommentId", None):
        return None
    for group in obj.InList:
        if (_is_marker_group(group) and obj in group.Group
                and getattr(obj, "MCPCommentMarker", None) == f"{group.MCPCommentGroup}/{obj.Name}"):
            return obj.MCPCommentId
    return None


def _sync_markers(doc: Any, store: dict[str, Any]) -> int:
    desired = {
        item["id"]: (number, item)
        for number, item in enumerate(store["comments"], 1)
        if item["status"] != "resolved"
    }
    group = next((obj for obj in doc.Objects if _is_marker_group(obj)), None)
    if group is None:
        if not desired:
            return 0
        # FreeCAD assigns a unique Name if a user's group already uses this one.
        group = doc.addObject("App::DocumentObjectGroup", "MCP_Comment_Markers")
        _tag(group, "MCPCommentGroup", f"FreeCADMCP/1/{group.Name}")
        _detach_new_marker(group)

    markers = {}
    for obj in list(group.Group):
        key = marker_comment_id(obj)
        if not key:
            continue
        if any(parent != group for parent in obj.InList):
            raise ValueError(f"Comment marker {obj.Name} is in use by another object.")
        if key not in desired:
            doc.removeObject(obj.Name)
        else:
            markers[key] = obj

    for key, (number, item) in desired.items():
        marker = markers.get(key)
        if marker is None:
            # An annotation has no solid or mass to include in model calculations.
            marker = doc.addObject("App::Annotation", "MCP_Comment")
            _tag(marker, "MCPCommentId", key)
            _tag(marker, "MCPCommentMarker", f"{group.MCPCommentGroup}/{marker.Name}")
            _detach_new_marker(marker)
            group.addObject(marker)
            if marker_comment_id(marker) != key:
                raise RuntimeError("Could not attach the comment marker to its group.")
        point = item["anchor"]["position"]
        marker.Position = FreeCAD.Vector(point["x"], point["y"], point["z"])
        marker.LabelText = [f"[{number}]"]
        marker.Label = f"[{number}] {item['text'].splitlines()[0][:60]}"
        view = getattr(marker, "ViewObject", None)
        if view:
            view.FontSize = 16
            view.TextColor = (0.0, 0.55, 0.2) if item["status"] == "resolution_proposed" else (0.9, 0.35, 0.0)
    doc.recompute()
    return len(desired)


def _apply_markers(doc: Any, store: dict[str, Any], *, persist: bool) -> int:
    """Roll back marker edits if rendering or publication of the sidecar fails."""
    if doc.HasPendingTransaction:
        raise RuntimeError("Finish the current document transaction before changing comments.")
    undo_mode = doc.UndoMode
    try:
        if not undo_mode:
            doc.UndoMode = 1
        doc.openTransaction("Sync spatial comments")
        try:
            count = _sync_markers(doc, store)
            with published_comments(doc, store) if persist else nullcontext():
                doc.commitTransaction()
            return count
        except BaseException:
            doc.abortTransaction()
            doc.recompute()
            raise
    finally:
        if not undo_mode:
            doc.UndoMode = undo_mode


def render_comment_markers(doc: Any) -> dict[str, Any]:
    store = load_comment_store(doc)
    count = _apply_markers(doc, store, persist=False)
    return {"success": True, "marker_count": count}
