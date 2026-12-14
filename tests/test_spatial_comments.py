import importlib.util
import json
import uuid
import sys
import types
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

ADDON_DIR = Path(__file__).resolve().parents[1] / "addon" / "FreeCADMCP"
COMMENTS_PATH = ADDON_DIR / "rpc_server" / "comments.py"


class FakeVector:
    def __init__(self, x: float, y: float, z: float) -> None:
        self.x = x
        self.y = y
        self.z = z


class FakeFaceSurface:
    @staticmethod
    def parameter(_center: FakeVector) -> tuple[int, int]:
        return 0, 0


class FakeFace:
    CenterOfMass = FakeVector(10.0, 20.0, 30.0)
    Surface = FakeFaceSurface()
    Area = 42.0

    @staticmethod
    def normalAt(_u: int, _v: int) -> FakeVector:
        return FakeVector(0.0, 0.0, 1.0)


class FakeShape:
    BoundBox = types.SimpleNamespace(Center=FakeVector(1.0, 2.0, 3.0))

    @staticmethod
    def getElement(name: str) -> FakeFace:
        if name != "Face1":
            raise ValueError(name)
        return FakeFace()


class FakeObject:
    Name = "Body"
    Label = "case"
    TypeId = "PartDesign::Body"
    Shape = FakeShape()
    Placement = types.SimpleNamespace(Base=FakeVector(4.0, 5.0, 6.0))


class FakeDocument:
    def __init__(self, file_name: Path) -> None:
        self.Name = "Doc"
        self.Uid = str(uuid.uuid4())
        self.FileName = str(file_name)
        self.objects = {"Body": FakeObject()}

    def getObject(self, name: str) -> object | None:
        return self.objects.get(name)


@contextmanager
def load_comments_module(app_data_dir: Path) -> Iterator[types.ModuleType]:
    module_names = ["FreeCAD", "FreeCADGui", "rpc_server", "rpc_server.comment_store"]
    missing = object()
    saved = {name: sys.modules.get(name, missing) for name in module_names}

    warnings: list[str] = []
    freecad = types.ModuleType("FreeCAD")
    freecad.Console = types.SimpleNamespace(
        PrintWarning=warnings.append,
        PrintMessage=lambda _message: None,
    )
    freecad.getUserAppDataDir = lambda: str(app_data_dir)
    freecad.Vector = FakeVector

    freecad_gui = types.ModuleType("FreeCADGui")
    freecad_gui.Selection = types.SimpleNamespace(getSelectionEx=lambda _doc_name: [])

    sys.path.insert(0, str(ADDON_DIR))
    sys.modules.pop("rpc_server", None)
    sys.modules.pop("rpc_server.comment_store", None)
    sys.modules["FreeCAD"] = freecad
    sys.modules["FreeCADGui"] = freecad_gui

    module_name = f"_comments_test_{id(app_data_dir)}"
    try:
        spec = importlib.util.spec_from_file_location(module_name, COMMENTS_PATH)
        if spec is None or spec.loader is None:
            raise ImportError(f"Cannot load comments from {COMMENTS_PATH}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        spec.loader.exec_module(module)
        module.storage = sys.modules["rpc_server.comment_store"]
        module._test_warnings = warnings
        yield module
    finally:
        sys.path.pop(0)
        sys.modules.pop(module_name, None)
        for name, value in saved.items():
            if value is missing:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = value


def test_create_comment_enriches_subelement_anchor_and_persists(tmp_path: Path) -> None:
    doc = FakeDocument(tmp_path / "model.FCStd")
    with load_comments_module(tmp_path) as comments:
        comment = comments.create_comment(
            doc,
            {
                "id": "comment-1",
                "text": "Round this face for finger comfort.",
                "anchor": {
                    "type": "subelement",
                    "object_name": "Body",
                    "subelement": "Face1",
                    "position": {"x": 9.0, "y": 8.0, "z": 7.0},
                },
            },
        )

        assert comment["id"] == "comment-1"
        assert comment["thread_id"] == "comment-1"
        assert comment["status"] == "open"
        assert comment["anchor"]["type"] == "subelement"
        signature = comment["anchor"]["geometry_signature"]
        assert signature["object_name"] == "Body"
        assert signature["object_type"] == "PartDesign::Body"
        assert signature["center"] == {"x": 10.0, "y": 20.0, "z": 30.0}
        assert signature["normal"] == {"x": 0.0, "y": 0.0, "z": 1.0}
        assert signature["measure"] == 42.0

        store = comments.load_comment_store(doc)
        assert store["comments"][0]["id"] == "comment-1"
        assert Path(store["sidecar_path"]).name == "model.FCStd.comments.json"


def test_missing_anchor_object_fails_clearly(tmp_path: Path) -> None:
    doc = FakeDocument(tmp_path / "model.FCStd")
    with (
        load_comments_module(tmp_path) as comments,
        pytest.raises(ValueError, match="Missing"),
    ):
        comments.create_comment(
            doc,
            {
                "text": "Attach to missing object.",
                "anchor": {"type": "object", "object_name": "Missing"},
            },
        )


def test_update_can_propose_but_not_confirm_resolution(tmp_path: Path) -> None:
    doc = FakeDocument(tmp_path / "model.FCStd")
    with load_comments_module(tmp_path) as comments:
        comments.create_comment(
            doc,
            {
                "id": "comment-1",
                "text": "Needs review.",
                "anchor": {"type": "object", "object_name": "Body"},
            },
        )

        with pytest.raises(ValueError, match="Final resolution"):
            comments.update_comment(doc, "comment-1", {"status": "resolved"})

        proposed = comments.update_comment(
            doc,
            "comment-1",
            {"status": "resolution_proposed", "resolution_note": "Done."},
        )
        assert proposed["status"] == "resolution_proposed"

        resolved = comments.confirm_comment_resolution(doc, "comment-1", "Accepted.")
        assert resolved["status"] == "resolved"
        assert resolved["resolution_note"] == "Accepted."
        assert comments.list_comments(doc) == []
        assert len(comments.list_comments(doc, {"include_resolved": True})) == 1


@pytest.mark.parametrize("contents", ["not-json", '{"version": 2, "comments": []}', '{"version": 1, "comments": [null]}'])
def test_invalid_sidecar_is_left_intact(tmp_path: Path, contents: str) -> None:
    doc = FakeDocument(tmp_path / "model.FCStd")
    sidecar = tmp_path / "model.FCStd.comments.json"
    sidecar.write_text(contents, encoding="utf-8")
    with load_comments_module(tmp_path) as comments:
        with pytest.raises(ValueError):
            comments.render_comment_markers(doc)
        with pytest.raises(ValueError):
            comments.create_comment(doc, example())
        assert sidecar.read_text(encoding="utf-8") == contents


def example() -> dict:
    return {"id": "first", "text": "Check fit", "anchor": {"type": "object", "object_name": "Body"}}


@pytest.mark.parametrize("anchor", [
    {},
    {"type": "point", "position": {"x": 1, "y": 2}},
    {"type": "point", "position": {"x": 1, "y": 2, "z": True}},
    {"type": "point", "position": {"x": float("nan"), "y": 2, "z": 3}},
    {"type": "point", "position": {"x": 1, "y": float("inf"), "z": 3}},
    {"type": "object"},
    {"type": "subelement", "object_name": "Body", "subelement": "Face42"},
    {"type": "subelement", "subelement": "Face1"},
])
def test_bad_anchor_fails_before_any_side_effect(tmp_path: Path, anchor: dict) -> None:
    doc = FakeDocument(tmp_path / "model.FCStd")
    with load_comments_module(tmp_path) as comments:
        with pytest.raises(ValueError):
            comments.create_comment(doc, dict(example(), anchor=anchor), render=True)
        assert not list(tmp_path.iterdir())


def test_invalid_changes_and_missing_delete_do_not_rewrite_store(tmp_path: Path) -> None:
    doc = FakeDocument(tmp_path / "model.FCStd")
    with load_comments_module(tmp_path) as comments:
        comments.create_comment(doc, example())
        path = Path(comments.sidecar_path_for_doc(doc))
        before = path.read_bytes()
        with pytest.raises(ValueError, match="unique"):
            comments.create_comment(doc, example())
        with pytest.raises(ValueError, match="text"):
            comments.update_comment(doc, "first", {"text": "  "})
        with pytest.raises(ValueError, match="open"):
            comments.create_comment(doc, dict(example(), status="resolved"))
        with pytest.raises(ValueError, match="proposed"):
            comments.confirm_comment_resolution(doc, "first")
        assert not comments.delete_comment(doc, "missing", render=True)
        assert path.read_bytes() == before


def test_save_as_and_first_save_preserve_source_identity(tmp_path: Path) -> None:
    doc = FakeDocument(tmp_path / "unused")
    doc.FileName = ""
    with load_comments_module(tmp_path) as comments:
        observer = comments.storage.CommentSaveObserver()
        comments.create_comment(doc, example())
        scratch = Path(comments.sidecar_path_for_doc(doc))
        other = FakeDocument(tmp_path / "unused")
        other.FileName = ""
        assert other.Name == doc.Name
        assert comments.list_comments(other) == []
        observer.slotBeforeChangeDocument(doc, "FileName")
        doc.FileName = str(tmp_path / "first.FCStd")
        first = Path(doc.FileName + ".comments.json")
        assert scratch.is_file() and not first.exists()
        observer.slotFinishSaveDocument(doc, doc.FileName)
        assert not scratch.exists()
        assert comments.list_comments(doc)[0]["text"] == "Check fit"
        observer.slotBeforeChangeDocument(doc, "FileName")
        doc.FileName = str(tmp_path / "second.FCStd")
        observer.slotFinishSaveDocument(doc, doc.FileName)
        comments.update_comment(doc, "first", {"text": "New review"})
        assert comments.list_comments(doc)[0]["text"] == "New review"
        assert json.loads(first.read_text(encoding="utf-8"))["comments"][0]["text"] == "Check fit"


def test_save_as_conflict_keeps_both_files_and_can_retry(tmp_path: Path) -> None:
    doc = FakeDocument(tmp_path / "first.FCStd")
    with load_comments_module(tmp_path) as comments:
        observer = comments.storage.CommentSaveObserver()
        comments.create_comment(doc, example())
        first = Path(comments.sidecar_path_for_doc(doc))
        source = first.read_bytes()
        observer.slotBeforeChangeDocument(doc, "FileName")
        doc.FileName = str(tmp_path / "other.FCStd")
        other = tmp_path / "other.FCStd.comments.json"
        other.write_text("unrelated", encoding="utf-8")
        observer.slotFinishSaveDocument(doc, doc.FileName)
        assert comments._test_warnings
        with pytest.raises(RuntimeError, match="pending"):
            comments.update_comment(doc, "first", {"text": "do not redirect"})
        assert first.read_bytes() == source
        assert other.read_bytes() == b"unrelated"
        other.rename(tmp_path / "preserved.json")
        observer.slotFinishSaveDocument(doc, doc.FileName)
        assert comments.list_comments(doc)[0]["text"] == "Check fit"


def test_different_document_at_same_path_does_not_inherit_a_sidecar(tmp_path: Path) -> None:
    path = tmp_path / "same.FCStd"
    with load_comments_module(tmp_path) as comments:
        comments.create_comment(FakeDocument(path), example())
        with pytest.raises(ValueError, match="another document"):
            comments.list_comments(FakeDocument(path))


def test_failed_publication_and_commit_preserve_original_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    doc = FakeDocument(tmp_path / "model.FCStd")
    with load_comments_module(tmp_path) as comments:
        comments.create_comment(doc, example())
        path = Path(comments.sidecar_path_for_doc(doc))
        before = path.read_bytes()
        with monkeypatch.context() as patch:
            def fail(*args: object) -> None:
                raise OSError("write failed")

            patch.setattr(comments.storage.os, "replace", fail)
            with pytest.raises(OSError, match="write failed"):
                comments.update_comment(doc, "first", {"text": "Changed"})
        assert list(tmp_path.iterdir()) == [path]
        assert path.read_bytes() == before
        with pytest.raises(RuntimeError, match="commit failed"):
            with comments.storage.published_comments(doc, {"comments": []}):
                raise RuntimeError("commit failed")
        assert path.read_bytes() == before
