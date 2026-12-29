"""The rotation axis of a Placement dict must reach FreeCAD as it was given."""

import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace as NS
from typing import Any

import pytest


@pytest.fixture
def mapper(monkeypatch: pytest.MonkeyPatch) -> Any:
    freecad = NS(
        Document=object,
        DocumentObject=object,
        Vector=lambda x, y, z: (x, y, z),
        Rotation=lambda axis, angle: NS(Axis=axis, Angle=angle),
        Placement=lambda base, rotation: NS(Base=base, Rotation=rotation),
        Console=NS(PrintError=lambda message: None),
    )
    monkeypatch.setitem(sys.modules, "FreeCAD", freecad)
    path = Path(__file__).resolve().parents[1] / "addon/FreeCADMCP/rpc_server/property_mapper.py"
    spec = importlib.util.spec_from_file_location("_placement_property_mapper", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    "rotation, expected_axis",
    [
        ({"Axis": {"x": 1}, "Angle": 90}, (1, 0, 0)),
        ({"Axis": {"y": 1}, "Angle": 90}, (0, 1, 0)),
        ({"Axis": {"x": 1, "y": 0, "z": 0}, "Angle": 90}, (1, 0, 0)),
        ({"Axis": {"z": -1}, "Angle": 90}, (0, 0, -1)),
        ({"Axis": {}, "Angle": 90}, (0, 0, 1)),
        ({"Axis": {"x": 0}, "Angle": 90}, (0, 0, 1)),
        ({"Axis": {"x": 0, "y": 0, "z": 0}, "Angle": 90}, (0, 0, 1)),
        ({"Angle": 90}, (0, 0, 1)),
    ],
)
def test_rotation_axis(mapper: Any, rotation: dict[str, Any], expected_axis: tuple) -> None:
    obj = NS(TypeId="Part::Box", PropertiesList=["Placement"], Placement=None)
    mapper.set_object_property(NS(), obj, {"Placement": {"Rotation": rotation}})
    assert obj.Placement.Rotation.Axis == expected_axis
    assert obj.Placement.Rotation.Angle == 90
