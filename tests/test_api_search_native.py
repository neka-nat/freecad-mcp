"""Opt-in: the API index of a real FreeCAD install, also run by the Windows CI job."""

import json
import os

import pytest

from freecad_mcp.api_search import Index, IndexCache, search

COMMAND = json.loads(os.environ.get("FREECAD_TEST_COMMAND", "null"))
pytestmark = pytest.mark.skipif(COMMAND is None, reason="set FREECAD_TEST_COMMAND to a JSON argv")


@pytest.fixture(scope="module")
def index() -> Index:
    return IndexCache().get(COMMAND)


def test_full_index_includes_document_object_types(index: Index) -> None:
    assert not any("types are missing" in note for note in index.notes), index.notes


def test_compiled_function_has_its_docstring_signature(index: Index) -> None:
    first = search(index, "makeBox").splitlines()
    assert first[0].startswith("FreeCAD 1.")
    assert any(line.startswith("Part.makeBox(length,width,height,[pnt,dir])  function") for line in first)


def test_most_part_callables_have_a_signature(index: Index) -> None:
    callables = [e for e in index.entries if e.name.startswith("Part.") and e.kind in ("function", "method")]
    assert len(callables) > 300
    assert sum(1 for e in callables if e.signature) / len(callables) >= 0.4


def test_sketch_methods_live_on_the_sketch_python_class(index: Index) -> None:
    add_geometry = index.by_name["sketcher.sketchobject.addgeometry"]
    assert add_geometry.kind == "method" and add_geometry.signature
    assert "Sketcher.SketchObject" in index.by_name["sketcher::sketchobject"].see
    assert "FreeCAD.DocumentObject" in index.by_name["sketcher.sketchobject"].see


def test_callable_without_signature_keeps_its_description(index: Index) -> None:
    hits = [line for line in search(index, "abortTransaction").splitlines() if "abortTransaction(...)" in line]
    assert hits and "transaction" in hits[0].split("  method  ")[1].lower()


def test_pad_properties_carry_group_and_enumeration(index: Index) -> None:
    assert index.by_name["partdesign::pad"].kind == "type"
    length = index.by_name["partdesign::pad.length"]
    assert (length.kind, length.group) == ("property", "Side1")
    assert "UpToFace" in index.by_name["partdesign::pad.type"].enum


def test_inherited_members_are_listed_once_and_overrides_under_their_class(index: Index) -> None:
    assert "part.edge.cut" not in index.by_name  # Shape.cut, inherited unchanged
    assert index.by_name["part.shape.cut"].kind == "method"
    circle = index.by_name["draft.circle.execute"]  # overrides the no-op DraftObject.execute
    assert circle.doc != index.by_name["draft.draftobject.execute"].doc


def test_python_factory_functions_are_indexed(index: Index) -> None:
    for name in ("ObjectsFem.makeMaterialSolid", "Draft.make_wire", "BasicShapes.Shapes.addTube",
                 "BOPTools.SplitAPI.booleanFragments", "BOPTools.JoinFeatures.makeConnect"):
        assert index.by_name[name.lower()].kind == "function", name


def test_exact_lookup_keeps_case_and_follows_inherited_members(index: Index) -> None:
    array = search(index, "Draft.array")
    assert "exact match" in array.splitlines()[0] and "\nDraft.array(" in array  # the factory, not the Array class
    solid = search(index, "Part.Solid.makeFillet")
    assert "exact match" in solid.splitlines()[0] and "\nPart.Shape.makeFillet(" in solid
