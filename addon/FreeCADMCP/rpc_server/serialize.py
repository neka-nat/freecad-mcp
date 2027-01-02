import FreeCAD as App
import math
from typing import Any


def _get_optional_app_type(name: str) -> type | tuple[type, ...] | None:
    value = getattr(App, name, None)
    if isinstance(value, type):
        return value
    if isinstance(value, tuple) and all(isinstance(item, type) for item in value):
        return value
    return None


_COLOR_TYPE = _get_optional_app_type("Color")
_DOCUMENT_OBJECT_TYPE = _get_optional_app_type("DocumentObject")


def serialize_value(value: Any) -> Any:
    # Python's XML-RPC writer only accepts signed 32-bit integers. FreeCAD
    # properties can hold wider values; use exact decimal text, just as task
    # history does, rather than failing the entire object query.
    if isinstance(value, int) and not -(2**31) <= value < 2**31:
        return str(value)
    if value is None or isinstance(value, (int, float, str, bool)):
        return value
    elif isinstance(value, dict):
        return {str(k): serialize_value(v) for k, v in value.items()}
    elif _DOCUMENT_OBJECT_TYPE is not None and isinstance(value, _DOCUMENT_OBJECT_TYPE):
        return value.Name
    elif isinstance(value, App.Vector):
        return {"x": value.x, "y": value.y, "z": value.z}
    elif isinstance(value, App.Rotation):
        return {
            "Axis": {"x": value.Axis.x, "y": value.Axis.y, "z": value.Axis.z},
            "Angle": math.degrees(value.Angle),
        }
    elif isinstance(value, App.Placement):
        return {
            "Base": serialize_value(value.Base),
            "Rotation": serialize_value(value.Rotation),
        }
    elif isinstance(value, (list, tuple)):
        return [serialize_value(v) for v in value]
    elif _COLOR_TYPE is not None and isinstance(value, _COLOR_TYPE):
        return tuple(value)
    else:
        return str(value)


def serialize_shape(shape):
    if shape is None:
        return None
    try:
        result = {
            "Volume": shape.Volume,
            "Area": shape.Area,
            "VertexCount": len(shape.Vertexes),
            "EdgeCount": len(shape.Edges),
            "FaceCount": len(shape.Faces),
        }
    except Exception as e:
        return {"error": f"invalid shape: {str(e)}"}

    # Separate try: a shape can carry measurements yet no usable bounding box,
    # and losing the volume over a missing bbox is the worse trade.
    try:
        bb = shape.BoundBox
        result["BoundBox"] = {
            "XMin": round(bb.XMin, 4),
            "XMax": round(bb.XMax, 4),
            "YMin": round(bb.YMin, 4),
            "YMax": round(bb.YMax, 4),
            "ZMin": round(bb.ZMin, 4),
            "ZMax": round(bb.ZMax, 4),
        }
    except Exception:
        pass
    return result


def serialize_view_object(view):
    if view is None:
        return None
    result = {}
    try:
        result["ShapeColor"] = serialize_value(view.ShapeColor)
    except AttributeError:
        pass
    try:
        result["Transparency"] = view.Transparency
    except AttributeError:
        pass
    try:
        result["Visibility"] = view.Visibility
    except AttributeError:
        pass
    return result


def serialize_object(obj):
    if isinstance(obj, list):
        return [serialize_object(item) for item in obj]
    elif isinstance(obj, App.Document):
        return {
            "Name": obj.Name,
            "Label": obj.Label,
            "FileName": obj.FileName,
            "Objects": [serialize_object(child) for child in obj.Objects],
        }
    else:
        result = {
            "Name": obj.Name,
            "Label": obj.Label,
            "TypeId": obj.TypeId,
            "Properties": {},
            "Placement": serialize_value(getattr(obj, "Placement", None)),
            "Shape": serialize_shape(getattr(obj, "Shape", None)),
            "ViewObject": {},
        }

        for prop in obj.PropertiesList:
            try:
                result["Properties"][prop] = serialize_value(getattr(obj, prop))
            except Exception as e:
                result["Properties"][prop] = f"<error: {str(e)}>"

        if hasattr(obj, "ViewObject") and obj.ViewObject is not None:
            view = obj.ViewObject
            result["ViewObject"] = serialize_view_object(view)

        return result
