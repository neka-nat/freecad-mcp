"""Index the Python API of the installed FreeCAD.

This file runs inside ``freecadcmd`` (FreeCAD's own Python, 3.8 or later), not
in the MCP server: ``build_script`` returns its source plus a call to
``main``, and the server runs that through ``run_headless``. It prints two
lines, ``<MARKER> modules <json>`` and then ``<MARKER> types <json>``. The
modules line comes first, so a native crash while creating document object
types still leaves a usable index of the modules.
"""

from __future__ import annotations

import importlib
import inspect
import json
import sys
from pathlib import Path
from typing import Any, Iterable, Iterator

MARKER = "@@freecad-mcp-api-index@@"
KINDS = ("function", "class", "method", "attribute", "type", "property")
DEFAULT_MODULES = (
    "FreeCAD", "Part", "Sketcher", "PartDesign", "Draft", "Mesh", "MeshPart", "Fem",
    "TechDraw", "Import", "Surface", "Points", "Measure", "Materials", "Path", "Arch",
    "BOPTools", "ObjectsFem", "BasicShapes",
    # These two packages export almost nothing; their functions live in submodules.
    "BasicShapes.Shapes", "BOPTools.SplitAPI", "BOPTools.JoinAPI", "BOPTools.SplitFeatures",
    "BOPTools.JoinFeatures",
    # Their namespaces are almost empty, but importing them registers document object types.
    "Spreadsheet", "CAM", "Assembly", "BIM",
)
DOC_LIMIT = 1500


def build_script(modules: Iterable[str] = DEFAULT_MODULES) -> str:
    """Return the code to run in freecadcmd: this module plus a call to main()."""
    return Path(__file__).read_text(encoding="utf-8") + f"\nmain({list(modules)!r})\n"


def _cut(doc: str) -> str:
    doc = inspect.cleandoc(doc)
    if len(doc) > DOC_LIMIT:
        return doc[:DOC_LIMIT].rstrip() + "\n(docstring cut)"
    return doc


def _kind(obj: Any, in_class: bool) -> str:
    if inspect.isclass(obj):
        return "class"
    if callable(obj):
        return "method" if in_class else "function"
    return "attribute"


def _doc(obj: Any, kind: str) -> str:
    if kind == "attribute" and not hasattr(type(obj), "__get__"):
        return ""  # a plain value such as an int would report its type's docstring
    doc = getattr(obj, "__doc__", None)
    return _cut(doc) if isinstance(doc, str) else ""


def _signature(name: str, obj: Any, doc: str, in_class: bool) -> str | None:
    try:
        signature = inspect.signature(obj)
        params = list(signature.parameters.values())
        if in_class and params and params[0].name == "self":
            signature = signature.replace(parameters=params[1:])
        return name + str(signature)
    except Exception:
        pass
    for line in doc.splitlines():
        signature = doc_signature(name, line.strip())
        if signature:
            return signature
    return None


def doc_signature(name: str, line: str) -> str | None:
    """The signature at the start of a docstring line, as compiled FreeCAD functions write it.

    "makeBox(length,width,height,[pnt,dir]) -- Make a box ...", "recompute(recursive=False): ..."
    and "makeFillet(radius, edgeList) -> Shape" give the call and its return type only.
    """
    if not line.startswith(name + "("):
        return None
    depth = 0
    for end, char in enumerate(line):
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                break
    else:
        return line.split(" -- ", 1)[0].rstrip()  # unbalanced: keep the line up to its description
    returns = line[end + 1:].split(" -- ", 1)[0].split(": ", 1)[0].rstrip(" :")
    return line[:end + 1] + (returns if returns.lstrip().startswith("->") else "")


def _entry(qualified: str, name: str, obj: Any, in_class: bool) -> dict[str, Any]:
    kind = _kind(obj, in_class)
    doc = _doc(obj, kind)
    signature = None if kind == "attribute" else _signature(name, obj, doc, in_class)
    return {"name": qualified, "kind": kind, "signature": signature, "doc": doc}


def _public(obj: Any) -> Iterator[tuple[str, Any]]:
    try:
        names = sorted(dir(obj))
    except Exception:
        return
    for name in names:
        if name.startswith("_"):
            continue
        try:
            value = getattr(obj, name)
        except Exception:
            continue  # e.g. a descriptor that needs an instance
        if not inspect.ismodule(value):
            yield name, value


def _members(owner: str, cls: Any, providers: list[Any], skip: Iterable[str] = ()) -> list[dict[str, Any]]:
    """Public members of ``cls``, except those an indexed base already lists unchanged."""
    inherited = set()
    for provider in providers:
        try:
            inherited.update(dir(provider))
        except Exception:
            pass
    try:
        own = set(vars(cls))  # members cls defines or overrides itself
    except Exception:
        own = set()
    skip = set(skip)
    entries = []
    for name, value in _public(cls):
        if name in skip or (name in inherited and name not in own):
            continue
        try:
            entries.append(_entry(owner + "." + name, name, value, True))
        except Exception:
            continue
    return entries


class _Classes:
    """The indexed classes by id. Each one lists the members it exposes."""

    def __init__(self, modules: Iterable[str]) -> None:
        self.names: dict[int, str] = {}
        self._taken: set[str] = set()
        # FreeCAD names its wrapper classes after these: App.DocumentObject, Base.Persistence.
        self._packages = set(modules) | {"App", "Base", "Data"}

    def claim(self, cls: Any, name: str) -> None:
        if id(cls) not in self.names:
            self.names[id(cls)] = name
            self._taken.add(name)

    def providers(self, bases: Iterable[Any]) -> list[Any]:
        return [base for base in bases if id(base) in self.names]

    def see(self, bases: Iterable[Any]) -> list[str]:
        return [self.names[id(base)] for base in self.providers(bases)]

    def add_unexposed(self, cls: Any, entries: list[dict[str, Any]]) -> None:
        """Index the FreeCAD classes in the MRO of ``cls`` that no module exposes, bases first.

        Sketcher's addConstraint, for example, lives on Sketcher.SketchObject,
        the Python class of a sketch, which the Sketcher module does not export.
        """
        for base in reversed(inspect.getmro(cls)):
            module = str(getattr(base, "__module__", "") or "")
            name = f"{module}.{base.__name__}"
            if (id(base) in self.names or base.__name__.startswith("_") or name in self._taken
                    or module.split(".")[0] not in self._packages):
                continue
            self.claim(base, name)
            entry = _entry(name, base.__name__, base, False)
            bases = inspect.getmro(base)[1:]
            entry["see"] = self.see(bases)
            entries.append(entry)
            entries.extend(_members(name, base, self.providers(bases)))


def _module_entries(modules: Iterable[str]) -> tuple[list[dict[str, Any]], dict[str, str], _Classes]:
    loaded: list[tuple[str, list[tuple[str, Any]]]] = []
    errors: dict[str, str] = {}
    for module_name in modules:
        try:
            loaded.append((module_name, list(_public(importlib.import_module(module_name)))))
        except Exception as exc:
            errors[module_name] = f"{type(exc).__name__}: {exc}"
    classes = _Classes(modules)
    for module_name, members in loaded:
        for name, obj in members:
            if inspect.isclass(obj):
                classes.claim(obj, module_name + "." + name)
    entries: list[dict[str, Any]] = []
    for module_name, members in loaded:
        for name, obj in members:
            qualified = module_name + "." + name
            try:
                entry = _entry(qualified, name, obj, False)
            except Exception:
                continue
            entries.append(entry)
            if not inspect.isclass(obj):
                continue
            if classes.names[id(obj)] != qualified:
                entry["see"] = [classes.names[id(obj)]]  # an alias: members are listed under the first name
                continue
            classes.add_unexposed(obj, entries)
            bases = inspect.getmro(obj)[1:]
            entry["see"] = classes.see(bases)
            entries.extend(_members(qualified, obj, classes.providers(bases)))
    return entries, errors, classes


def _ask(method: Any, prop: str) -> Any:
    try:
        return method(prop)
    except Exception:
        return None


def _property_entry(type_id: str, obj: Any, prop: str) -> dict[str, Any]:
    entry = {
        "name": type_id + "." + prop,
        "kind": "property",
        "type": _ask(obj.getTypeIdOfProperty, prop),
        "group": _ask(obj.getGroupOfProperty, prop),
        "doc": _cut(_ask(obj.getDocumentationOfProperty, prop) or ""),
    }
    enum = _ask(obj.getEnumerationsOfProperty, prop)
    if isinstance(enum, (list, tuple)) and enum:
        entry["enum"] = [str(value) for value in enum]
    return entry


def _type_entries(freecad: Any, classes: _Classes) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    listed: dict[int, str] = {}  # id of an object's Python class -> the type id listing its members
    doc = freecad.newDocument("FreeCADMCPApiIndex")
    try:
        for type_id in sorted(doc.supportedTypes()):
            try:
                obj = doc.addObject(type_id, "Probe")
            except Exception:
                continue  # abstract base types cannot be created
            props = list(obj.PropertiesList)
            py_class = type(obj)
            classes.add_unexposed(py_class, entries)
            mro = inspect.getmro(py_class)
            see = classes.see(mro)
            entries.append({"name": type_id, "kind": "type", "doc": "", "see": see})
            entries.extend(_property_entry(type_id, obj, prop) for prop in props if not prop.startswith("_"))
            # A generic wrapper (builtins.FeaturePython) has no name of its
            # own: its members are listed under the first type that uses it.
            if id(py_class) in listed:
                see.append(listed[id(py_class)])
            elif id(py_class) not in classes.names:
                listed[id(py_class)] = type_id
                entries.extend(_members(type_id, py_class, classes.providers(mro), skip=props))
            try:
                doc.removeObject(obj.Name)
            except Exception:
                pass
    finally:
        try:
            freecad.closeDocument(doc.Name)
        except Exception:
            pass
    return entries


def _version(freecad: Any) -> str:
    try:
        return ".".join(str(part) for part in freecad.Version()[:3])
    except Exception:
        return "unknown"


def _emit(section: str, payload: dict[str, Any]) -> None:
    # ASCII only: docstrings with "°" or "µ" stay intact on any console encoding.
    line = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
    sys.stdout.write("\n" + MARKER + " " + section + " " + line + "\n")
    sys.stdout.flush()


def main(modules: Iterable[str]) -> None:
    entries, errors, classes = _module_entries(modules)
    freecad = sys.modules.get("FreeCAD")
    _emit("modules", {"version": _version(freecad), "errors": errors, "entries": entries})
    _emit("types", {"entries": _type_entries(freecad, classes) if freecad else []})
