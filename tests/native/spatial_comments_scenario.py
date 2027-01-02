"""FreeCADCmd regression scenario. Only temporary models and sidecars are used."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

import FreeCAD as App

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "addon/FreeCADMCP"))
from rpc_server import comment_store, comments
import rpc_server.commands  # registers the document observer

DATA = {"text": "Check the corner", "anchor": {"type": "point", "position": {"x": 1, "y": 2, "z": 3}}}


def check_saves(root: Path) -> None:
    doc = App.newDocument("CommentTest")
    name = doc.Name
    comment = comments.create_comment(doc, DATA, render=True)
    scratch = Path(comments.sidecar_path_for_doc(doc))
    assert scratch.is_file()
    first = root / "first.FCStd"
    doc.saveAs(str(first))
    assert not scratch.exists()
    assert comments.list_comments(doc) == [comment]
    App.closeDocument(name)
    other = App.newDocument(name)
    assert comments.list_comments(other) == []
    App.closeDocument(other.Name)

    # Save As immediately after opening, before reading the first sidecar.
    doc = App.openDocument(str(first))
    doc.saveAs(str(root / "second.FCStd"))
    assert comments.list_comments(doc) == [comment]
    comments.update_comment(doc, comment["id"], {"text": "Changed"}, render=True)
    App.closeDocument(doc.Name)
    doc = App.openDocument(str(first))
    assert comments.list_comments(doc) == [comment]
    App.closeDocument(doc.Name)


def check_markers(root: Path) -> None:
    doc = App.newDocument("Review")
    path = root / "review.FCStd"
    doc.saveAs(str(path))
    existing = doc.addObject("App::DocumentObjectGroup", "MCP_Comment_Markers")
    box = doc.addObject("Part::Box", "Original")
    box.Length = 17
    existing.addObject(box)
    doc.recompute()
    data = {"text": "Check hole", "anchor": {
        "type": "subelement", "object_name": box.Name, "subelement": "Face6",
    }}
    key = comments.create_comment(doc, data, render=True)["id"]
    marker = next(obj for obj in doc.Objects if comments.marker_comment_id(obj) == key)
    assert not hasattr(marker, "Shape") and existing.Group == [box]
    group, = marker.InList
    assert group != existing
    sidecar = Path(comments.sidecar_path_for_doc(doc))
    backup = sidecar.rename(root / "moved.json")
    try:
        comments.render_comment_markers(doc)
    except ValueError as exc:
        assert "missing comment file" in str(exc)
    else:
        raise AssertionError("A missing sidecar must not erase the existing annotations")
    assert marker in group.Group and not sidecar.exists()
    backup.rename(sidecar)

    mixed = doc.addObject("Part::Box", "Mixed")
    mixed.Length = 17
    mixed.addProperty("App::PropertyString", "MCPCommentId")
    mixed.MCPCommentId = key
    group.addObject(mixed)
    user_note = doc.addObject("App::Annotation", "UserNote")
    user_note.addProperty("App::PropertyString", "MCPCommentId")
    user_note.MCPCommentId = key
    group.addObject(user_note)
    doc.recompute()
    assert comments.render_comment_markers(doc)["marker_count"] == 1
    assert user_note in group.Group and mixed in group.Group
    doc.removeObject("UserNote")
    assert comments.list_comments(doc)[0]["id"] == key
    comments.update_comment(doc, key, {"status": "resolution_proposed"}, render=True)
    comments.confirm_comment_resolution(doc, key, render=True)
    assert group.Group == [mixed]
    assert comments.list_comments(doc, {"include_resolved": True})[0]["status"] == "resolved"
    doc.save()
    App.closeDocument(doc.Name)
    doc = App.openDocument(str(path))
    for name in ("Original", "Mixed"):
        assert abs(doc.getObject(name).Shape.Volume - 1700.0) < 1e-6
    App.closeDocument(doc.Name)


def check_rollback(root: Path, undo_mode: int) -> None:
    doc = App.newDocument("Rollback")
    doc.saveAs(str(root / f"rollback{undo_mode}.FCStd"))
    doc.UndoMode = undo_mode
    undo_mode = doc.UndoMode  # FreeCAD 26.3 keeps undo on
    box = doc.addObject("Part::Box", "Design")
    doc.recompute()
    sidecar = Path(comments.sidecar_path_for_doc(doc))
    with patch.object(comment_store, "save_comment_store", side_effect=OSError("disk full")):
        try:
            comments.create_comment(doc, DATA, render=True)
        except OSError as exc:
            assert "disk full" in str(exc)
        else:
            raise AssertionError("Expected publication failure")
    assert doc.Objects == [box] and not sidecar.exists()
    key = comments.create_comment(doc, DATA, render=True)["id"]
    before = sidecar.read_bytes()
    marker = next(obj for obj in doc.Objects if comments.marker_comment_id(obj) == key)
    label = marker.Label
    sync = comments._sync_markers

    def fail_after_render(document: object, store: dict) -> None:
        sync(document, store)
        raise RuntimeError("render failed")

    with patch.object(comments, "_sync_markers", side_effect=fail_after_render):
        try:
            comments.delete_comment(doc, key, render=True)
        except RuntimeError as exc:
            assert "render failed" in str(exc)
        else:
            raise AssertionError("Expected render failure")
    assert sidecar.read_bytes() == before
    marker = next(obj for obj in doc.Objects if comments.marker_comment_id(obj) == key)
    assert marker.Label == label
    with patch.object(comment_store, "save_comment_store", side_effect=OSError("disk full")):
        try:
            comments.update_comment(doc, key, {"text": "Should roll back"}, render=True)
        except OSError:
            pass
        else:
            raise AssertionError("Expected update failure")
    assert marker.Label == label and sidecar.read_bytes() == before
    assert doc.UndoMode == undo_mode and not doc.HasPendingTransaction
    if undo_mode:
        doc.openTransaction("User edit")
        box.Length = 42
        try:
            comments.delete_comment(doc, key, render=True)
        except RuntimeError as exc:
            assert "transaction" in str(exc)
        else:
            raise AssertionError("Expected an existing transaction to block marker changes")
        assert doc.HasPendingTransaction and box.Length.Value == 42
        assert sidecar.read_bytes() == before
        doc.abortTransaction()
    App.closeDocument(doc.Name)


with TemporaryDirectory() as directory, patch.object(App, "getUserAppDataDir", return_value=directory):
    root = Path(directory)
    check_saves(root)
    check_markers(root)
    for mode in (0, 1):
        check_rollback(root, mode)
print("SPATIAL_COMMENTS_OK")
