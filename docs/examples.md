# Demos and examples

[Back to README](../README.md) · [Installation](installation.md) · [Tools](tools.md)

## Design demos

### Design a flange

![Designing a flange in FreeCAD](../assets/freecad_mcp4.gif)

### Design a toy car

![Designing a toy car in FreeCAD](../assets/make_toycar4.gif)

### Design a part from a 2D drawing

Input drawing:

![Input 2D drawing](../assets/b9-1.png)

Demo:

![Modelling the part from the drawing](../assets/from_2ddrawing.gif)

[Conversation history](https://claude.ai/share/7b48fd60-68ba-46fb-bb21-2fbb17399b48)

## Example scripts

| Example | Description |
| --- | --- |
| [Cantilever FEM analysis](../examples/cantilever_fem.py) | Build a cantilever, run CalculiX, and compare the results with an analytical solution. |
| [Google ADK agent](../examples/adk/agent.py) | Connect an ADK agent to the MCP server using a local checkout. |
| [LangChain / LangGraph agent](../examples/langchain/react.py) | Run an interactive CAD agent using MCP tools and a Groq model. |

The agent examples use optional third-party dependencies and provider
configuration. Adjust the repository path and model settings in each example
before running it; the LangChain example also expects `GROQ_API_KEY` in the
environment.

## Check hole spacing in a headless STL export

A plate needs two 5 mm holes spaced 40 ± 0.05 mm apart. Moving each hole
0.04 mm outward keeps each center within 0.05 mm of its target but puts
the holes 40.08 mm apart. Both plates have the same volume.

Review this script and pass it as `code` to
[`execute_code_headless`](execution.md#headless-execution) in trusted mode.
It measures the cylindrical faces before meshing and writes both STLs to a
new directory on the MCP server. The tool prints the path and measurements.

```python
from pathlib import Path
from tempfile import mkdtemp

import FreeCAD as App
import MeshPart
import Part

out = Path(mkdtemp(prefix="plate-", dir=Path.home()))
print(out)
for name, pitch in [("offset", 40.08), ("nominal", 40.00)]:
    plate = Part.makeBox(60, 40, 6, App.Vector(-30, -20, 0))
    for x in (-pitch / 2, pitch / 2):
        plate = plate.cut(Part.makeCylinder(2.5, 8, App.Vector(x, 0, -1)))
    left, right = sorted(
        f.Surface.Center.x for f in plate.Faces if isinstance(f.Surface, Part.Cylinder)
    )
    print(f"{name}: {right - left:.2f} mm apart, {plate.Volume:.2f} mm³")
    mesh = MeshPart.meshFromShape(
        Shape=plate, LinearDeflection=0.025, AngularDeflection=0.15, Relative=False
    )
    mesh.write(str(out / f"{name}.stl"))
```

To check the saved triangles independently, optionally use the Mesh Repair MCP
CLI outside FreeCAD. In the printed directory, save the drawing requirements
as `plate.json` using the same millimeter coordinates as the export.

```json
{
  "expected_holes": [
    {"center": [-20, 0], "diameter": 5, "tolerance": 0.05},
    {"center": [20, 0], "diameter": 5, "tolerance": 0.05}
  ],
  "expected_hole_spacing": {"distance": 40, "tolerance": 0.05}
}
```

```bash
uvx --from mesh-repair-mcp==0.6.0 mesh-repair check --contract plate.json nominal.stl
uvx --from mesh-repair-mcp==0.6.0 mesh-repair check --contract plate.json offset.stl
```

Expect `nominal.stl` to pass (exit 0). For `offset.stl`, both individual
holes pass but `checks.holes.spacing_status` is `fail` (exit 1). The error
is already in the CAD model. Correct the pitch and re-export.
