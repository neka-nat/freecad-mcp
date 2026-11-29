"""The API introspection script, run through run_headless with fake FreeCAD modules."""

import json
import sys
from pathlib import Path
from typing import Any

import pytest

import freecad_mcp.headless as headless
from freecad_mcp.api_introspect import MARKER, build_script, doc_signature
from freecad_mcp.headless import run_headless

PY = [sys.executable]  # stands in for freecadcmd: both accept `-c <code>`
MODULES = ["FreeCAD", "Part", "Sketcher", "Broken", "Draftish"]

FAKE_FREECAD = '''
import os

GuiUp = 0


def Version():
    return ["1", "1", "4", "", "https://github.com/FreeCAD/FreeCAD", ""]


class DocumentObject:
    """This is the father of all classes handled by the document"""

    Name = "Probe"
    _info = {}

    @property
    def PropertiesList(self):
        """A list of all property names."""
        return list(self._info)

    def recompute(self, recursive=False):
        """recompute(recursive=False): Recomputes this object"""

    def getTypeIdOfProperty(self, name):
        return self._info[name][0]

    def getGroupOfProperty(self, name):
        return self._info[name][1]

    def getDocumentationOfProperty(self, name):
        return self._info[name][2]

    def getEnumerationsOfProperty(self, name):
        return self._info[name][3]


class SketchObject(DocumentObject):
    """With this objects you can handle sketches"""

    _info = {
        "Label": ("App::PropertyString", "Base", "User name of the object", None),
        "Length": ("App::PropertyLength", "Side1", "Pad length", None),
        "Type": ("App::PropertyEnumeration", "Side1", "Pad type", ["Length", "UpToFace", "?TwoLengths"]),
        "_Body": ("App::PropertyLinkHidden", "Base", "", None),
    }

    def addConstraint(self, constraint):
        """addConstraint(constraint) -- Add a constraint to the sketch."""

    @property
    def ConstraintCount(self):
        """Number of constraints in this sketch."""


class FeaturePython(SketchObject):
    def addProperty(self, type, name):
        """addProperty(type, name) -- Add a generic property."""


# Like FreeCAD's wrapper types: named after their module, reachable only
# through a created object; FeaturePython is a generic "builtins" template.
SketchObject.__module__ = "Sketcher"
FeaturePython.__module__ = "builtins"
_wrappers = {"Fake::Pad": SketchObject, "Fake::PadPython": FeaturePython, "Fake::PadPython2": FeaturePython}
del SketchObject, FeaturePython


class _Document:
    def __init__(self, name):
        self.Name = name

    def supportedTypes(self):
        return ["Fake::Abstract", "Fake::Pad", "Fake::PadPython", "Fake::PadPython2"]

    def addObject(self, type_id, name):
        if os.environ.get("FAKE_FREECAD_CRASH"):
            os._exit(3)
        if type_id == "Fake::Abstract":
            raise TypeError("Type is abstract")
        return _wrappers[type_id]()

    def removeObject(self, name):
        pass


def newDocument(name):
    return _Document(name)


def closeDocument(name):
    pass
'''

FAKE_PART = '''
class Persistence:
    def dumpContent(self):
        """Dump the content of the object."""


class _Mixin:
    def isNull(self):
        """isNull() -- True if the shape is null."""


class _Compiled:
    """A C++ function stand-in: inspect.signature fails, as on FreeCAD builtins."""

    def __init__(self, doc):
        self.__doc__ = doc

    @property
    def __signature__(self):
        raise ValueError("no signature found for builtin")

    def __call__(self, *args):
        return None


makeBox = _Compiled(
    "makeBox(length,width,height,[pnt,dir]) -- Make a box located in pnt with the dimensions (length,width,height).\\n"
    "By default pnt=Vector(0,0,0) and dir=Vector(0,0,1)"
)
read = _Compiled("Load a shape from a file.")
recompute = _Compiled("recompute(recursive=False): Recomputes this object")
toNurbs = _Compiled("toNurbs((first: float, last: float)) -> NurbsCurve\\nConverts a curve to NURBS.")
longDoc = _Compiled("longDoc() -- " + "word " * 500)


class Shape(Persistence, _Mixin):
    """TopoShape is the OpenCasCade topological shape wrapper. Angles in °."""

    makeFillet = _Compiled(
        "Make fillet.\\nmakeFillet(radius,edgeList) -> Shape\\nmakeFillet(radius1,radius2,edgeList) -> Shape"
    )

    @property
    def Volume(self):
        """Total volume of the solids."""

    class _Boom:
        def __get__(self, obj, owner):
            raise RuntimeError("needs a valid shape")

    Exploding = _Boom()


class Edge(Shape):
    """An edge."""

    @property
    def Volume(self):
        """Always zero for an edge."""

    def tangentAt(self, u):
        """tangentAt(u) -- Tangent at the parameter."""


TopoShape = Shape
Persistence.__module__ = "Base"  # a FreeCAD base class that no indexed module exposes
_Persistence = Persistence
del Persistence
'''

FAKE_DRAFT = '''
def make_wire(pointslist, closed=False):
    """Create a Wire object from the given list of vectors."""
'''


def _run(tmp: Path, crash: bool = False) -> dict[str, Any]:
    fakes = tmp / "fakes"
    fakes.mkdir(exist_ok=True)
    for name, source in [
        ("FreeCAD", FAKE_FREECAD), ("Part", FAKE_PART), ("Draftish", FAKE_DRAFT), ("Sketcher", ""),
        ("Broken", 'raise ImportError("needs the GUI")\n'),
    ]:
        (fakes / f"{name}.py").write_text(source, encoding="utf-8")
    scripts = tmp / "scripts"
    scripts.mkdir(exist_ok=True)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(headless, "_script_dir", lambda: scripts)
        mp.setenv("PYTHONPATH", str(fakes))
        if crash:
            mp.setenv("FAKE_FREECAD_CRASH", "1")
        else:
            mp.delenv("FAKE_FREECAD_CRASH", raising=False)
        return run_headless(build_script(MODULES), 60, PY)


def _sections(output: str) -> list[tuple[str, dict[str, Any], str]]:
    found = []
    for line in output.splitlines():
        at = line.find(MARKER + " ")
        if at >= 0:
            section, _, payload = line[at + len(MARKER) + 1:].partition(" ")
            found.append((section, json.loads(payload), line))
    return found


@pytest.fixture(scope="module")
def run(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    return _run(tmp_path_factory.mktemp("introspect"))


@pytest.fixture(scope="module")
def modules(run: dict[str, Any]) -> dict[str, Any]:
    return dict((s, p) for s, p, _ in _sections(run["output"]))["modules"]


@pytest.fixture(scope="module")
def entries(run: dict[str, Any]) -> dict[str, dict[str, Any]]:
    sections = dict((s, p) for s, p, _ in _sections(run["output"]))
    return {e["name"]: e for s in ("modules", "types") for e in sections[s]["entries"]}


def test_modules_line_comes_before_types_line_and_both_are_ascii(run: dict[str, Any]) -> None:
    assert run["success"], run
    sections = _sections(run["output"])
    assert [s for s, _, _ in sections] == ["modules", "types"]
    assert all(line.isascii() for _, _, line in sections)


def test_non_ascii_docstring_survives_the_round_trip(entries: dict[str, dict[str, Any]]) -> None:
    assert entries["Part.Shape"]["doc"].endswith("Angles in °.")
    assert entries["Part.Shape"]["kind"] == "class"


def test_header_carries_version_and_import_failures(modules: dict[str, Any]) -> None:
    assert modules["version"] == "1.1.4"
    assert "ImportError: needs the GUI" in modules["errors"]["Broken"]
    assert set(modules["errors"]) == {"Broken"}


def test_python_function_signature_comes_from_inspect(entries: dict[str, dict[str, Any]]) -> None:
    assert entries["Draftish.make_wire"]["signature"] == "make_wire(pointslist, closed=False)"
    assert entries["Draftish.make_wire"]["kind"] == "function"


def test_compiled_function_signature_comes_from_its_docstring_line(entries: dict[str, dict[str, Any]]) -> None:
    assert entries["Part.makeBox"]["signature"] == "makeBox(length,width,height,[pnt,dir])"
    fillet = entries["Part.Shape.makeFillet"]
    assert fillet["kind"] == "method"
    assert fillet["signature"] == "makeFillet(radius,edgeList) -> Shape"


@pytest.mark.parametrize(("name", "signature"), [
    ("Part.recompute", "recompute(recursive=False)"),
    ("Part.toNurbs", "toNurbs((first: float, last: float)) -> NurbsCurve"),
])
def test_docstring_signature_ends_after_its_parentheses_and_return_type(
    entries: dict[str, dict[str, Any]], name: str, signature: str,
) -> None:
    assert entries[name]["signature"] == signature


def test_unbalanced_docstring_signature_keeps_the_text_before_its_description() -> None:
    assert doc_signature("frob", "frob(a, b -- broken docstring") == "frob(a, b"


def test_compiled_function_without_signature_line_has_none(entries: dict[str, dict[str, Any]]) -> None:
    assert entries["Part.read"]["signature"] is None
    assert entries["Part.read"]["doc"] == "Load a shape from a file."


def test_member_that_raises_on_access_is_skipped(entries: dict[str, dict[str, Any]]) -> None:
    assert "Part.Shape.Exploding" not in entries
    assert entries["Part.Shape.Volume"]["kind"] == "attribute"
    assert entries["Part.Shape.Volume"]["doc"] == "Total volume of the solids."


def test_module_constant_does_not_inherit_the_int_docstring(entries: dict[str, dict[str, Any]]) -> None:
    assert entries["FreeCAD.GuiUp"]["kind"] == "attribute"
    assert entries["FreeCAD.GuiUp"]["doc"] == ""


def test_private_names_and_submodules_are_not_indexed(entries: dict[str, dict[str, Any]]) -> None:
    assert not any("._" in name for name in entries)
    assert "FreeCAD.os" not in entries


def test_long_docstring_is_cut_and_marked(entries: dict[str, dict[str, Any]]) -> None:
    doc = entries["Part.longDoc"]["doc"]
    assert len(doc) < 1600
    assert doc.endswith("(docstring cut)")


def test_inherited_members_are_listed_once_under_the_indexed_base(entries: dict[str, dict[str, Any]]) -> None:
    assert entries["Part.Shape.makeFillet"]["kind"] == "method"
    assert "Part.Edge.makeFillet" not in entries
    assert entries["Part.Edge.tangentAt"]["signature"] == "tangentAt(u)"
    assert entries["Part.Edge"]["see"] == ["Part.Shape", "Base.Persistence"]


def test_override_is_listed_under_the_class_that_defines_it(entries: dict[str, dict[str, Any]]) -> None:
    assert entries["Part.Edge.Volume"]["doc"] == "Always zero for an edge."
    assert entries["Part.Shape.Volume"]["doc"] == "Total volume of the solids."


def test_unexposed_freecad_base_gets_its_own_entry(entries: dict[str, dict[str, Any]]) -> None:
    assert entries["Base.Persistence"]["kind"] == "class"
    assert entries["Base.Persistence.dumpContent"]["kind"] == "method"
    assert "Part.Shape.dumpContent" not in entries and "Part.Edge.dumpContent" not in entries
    assert entries["Part.Shape"]["see"] == ["Base.Persistence"]


def test_members_of_a_private_base_stay_with_the_class(entries: dict[str, dict[str, Any]]) -> None:
    assert entries["Part.Shape.isNull"]["kind"] == "method"
    assert "Part._Mixin" not in entries


def test_class_alias_points_to_its_first_name(entries: dict[str, dict[str, Any]]) -> None:
    assert entries["Part.TopoShape"]["kind"] == "class"
    assert entries["Part.TopoShape"]["see"] == ["Part.Shape"]
    assert "Part.TopoShape.makeFillet" not in entries


def test_type_points_to_its_python_class_entry(entries: dict[str, dict[str, Any]]) -> None:
    sketch = "Sketcher.SketchObject"
    assert entries[sketch]["kind"] == "class"
    assert entries[sketch]["see"] == ["FreeCAD.DocumentObject"]
    assert entries[sketch + ".addConstraint"]["signature"] == "addConstraint(constraint)"
    assert entries[sketch + ".ConstraintCount"]["kind"] == "attribute"
    assert sketch + ".recompute" not in entries
    assert entries["FreeCAD.DocumentObject.recompute"]["kind"] == "method"
    assert entries["Fake::Pad"]["see"] == [sketch, "FreeCAD.DocumentObject"]
    assert not any(name.startswith("Fake::Pad.") and entries[name]["kind"] != "property" for name in entries)


def test_generic_python_class_is_listed_once_under_a_type(entries: dict[str, dict[str, Any]]) -> None:
    assert entries["Fake::PadPython.addProperty"]["kind"] == "method"
    assert "Fake::PadPython.addConstraint" not in entries
    assert entries["Fake::PadPython"]["see"] == ["Sketcher.SketchObject", "FreeCAD.DocumentObject"]
    assert "Fake::PadPython2.addProperty" not in entries
    assert entries["Fake::PadPython2.Length"]["kind"] == "property"
    assert entries["Fake::PadPython2"]["see"] == ["Sketcher.SketchObject", "FreeCAD.DocumentObject", "Fake::PadPython"]


def test_abstract_type_is_skipped_and_properties_are_indexed(entries: dict[str, dict[str, Any]]) -> None:
    assert "Fake::Abstract" not in entries
    assert entries["Fake::Pad"]["kind"] == "type"
    length = entries["Fake::Pad.Length"]
    assert (length["kind"], length["type"], length["group"], length["doc"]) == (
        "property", "App::PropertyLength", "Side1", "Pad length",
    )
    assert "enum" not in length


def test_hidden_enumeration_value_is_kept(entries: dict[str, dict[str, Any]]) -> None:
    assert entries["Fake::Pad.Type"]["enum"] == ["Length", "UpToFace", "?TwoLengths"]


def test_private_properties_are_skipped(entries: dict[str, dict[str, Any]]) -> None:
    assert "Fake::Pad._Body" not in entries


def test_crash_while_creating_types_keeps_the_modules_line(tmp_path: Path) -> None:
    result = _run(tmp_path, crash=True)
    assert not result["success"]
    assert [s for s, _, _ in _sections(result["output"])] == ["modules"]
