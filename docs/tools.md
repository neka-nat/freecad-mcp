# Tools

[Back to README](../README.md) · [Configuration](configuration.md) · [Code execution](execution.md)

## Available tools

| Tool | Purpose |
| --- | --- |
| `create_document` | Create a new FreeCAD document. |
| `list_documents` | List open documents. |
| `reload_document` | [Reopen a clean document](execution.md#headless-execution) after external changes. Unsaved edits block the reload. Requires RPC protocol 8 or later. |
| `create_object` | Create an object in a document. |
| `edit_object` | Edit an object's properties. |
| `delete_object` | Delete an object from a document. |
| `get_objects` | Get all objects in a document. |
| `get_object` | Get one object in a document. |
| `get_view` | Get a screenshot of the active view. |
| `execute_code` | Execute Python code on FreeCAD's GUI thread. |
| `execute_code_async` | Start a background computation and return its job ID; use `commit()` for document and view access. |
| `get_async_status` | Get background job state and failure tracebacks without using the GUI thread. |
| `execute_code_headless` | Run a script in a separate `freecadcmd` process and return its exit status and output. |
| `get_rpc_status` | Report RPC and GUI-dispatch health, addon version, and version check without using the GUI thread. |
| `insert_part_from_library` | Insert a part from the [FreeCAD parts library](https://github.com/FreeCAD/FreeCAD-library). |
| `get_parts_list` | List parts in the [FreeCAD parts library](https://github.com/FreeCAD/FreeCAD-library). |
| `run_fem_analysis` | Run CalculiX on an existing analysis and return summary results. |
| `create_spatial_comment` | Attach feedback to a point, object, or subelement. |
| `list_spatial_comments` | List unresolved or filtered spatial comments for a document. |
| `propose_spatial_comment_resolution` | Mark a comment as ready for the user to confirm. |
| `delete_spatial_comment` | Delete a spatial feedback comment. |
| `get_current_selection_anchor` | Return the current FreeCAD selection as a reusable comment anchor. |

See [code execution](execution.md) for execution modes, shared script state,
background job tracking, and timeout handling.

The MCP server connects to the GUI addon on the first RPC-backed tool call.
Tool discovery and headless execution remain available when GUI RPC is unavailable.
Cancelling `execute_code_headless` terminates its subprocess and ordinary child
processes and waits for cleanup. Cancellation does not undo files already written;
children that deliberately detach from the process group may survive.

## Screenshot options

The following tools return optional screenshots: `create_object`, `edit_object`,
`delete_object`, `execute_code`, `insert_part_from_library`, `get_objects`,
`get_object`, `create_spatial_comment`, and `run_fem_analysis`.

| Parameter | Default | Purpose |
| --- | --- | --- |
| `include_screenshot` | `true` | Set to `false` for text-only feedback, such as analytical scripts or intermediate steps. |
| `view_name` | `"Isometric"` | Orient the returned screenshot, for example `"Front"`, `"Top"`, or `"Right"`. |

The [`--only-text-feedback` flag](configuration.md#text-feedback-and-screenshots)
suppresses these optional screenshots regardless of `include_screenshot`.

Use `get_view` to request a screenshot explicitly; it is available even with
`--only-text-feedback`. It takes `view_name` and optional `width`, `height`, and
`focus_object` parameters. With both dimensions omitted, images retain the viewport aspect ratio with a
maximum edge of 1024 pixels. With only one dimension supplied, the other uses
the viewport dimension. Optional screenshots are omitted when the requested
document is not the displayed document; they never show another document.
Capture fails if event processing changes the displayed document or view.
Compositor and framebuffer fallbacks produce the exact requested dimensions;
they preserve the viewport's aspect ratio and add transparent padding when needed.

Supported views are `Isometric`, `Front`, `Top`,
`Right`, `Back`, `Left`, `Bottom`, `Dimetric`, and `Trimetric`.

## Spatial feedback comments

Use matching versions of the server and addon with RPC protocol 7 or later. The five
comment tools are available in trusted mode. [Restricted mode](restricted-mode.md)
disables them on both sides.

1. Select an object, face, edge, or vertex in FreeCAD. In **MCP Addon**, choose
   **Add Spatial Comment**. Use **Edit Spatial Comment** to change the text.
2. Ask the client to review the relevant comments. A numbered annotation marks
   the recorded location. Check the geometry again after the model changes.
3. The client can call `propose_spatial_comment_resolution` with a note. The
   annotation changes from orange to green. Review the change and choose
   **Confirm Comment Resolution** to hide the marker. Use `include_resolved=true`
   to read the history. Trusted XML-RPC clients can also call
   `confirm_spatial_comment_resolution` directly.

![Numbered review annotations on a mounting plate in FreeCAD](../assets/spatial-comments.png)

`create_spatial_comment` uses the current selection by default. To place a
marker directly, pass an anchor such as
`{"type":"point","position":{"x":10,"y":5,"z":3}}`. To attach to a face, use
`{"type":"subelement","object_name":"Box","subelement":"Face1"}`. See the
[XML-RPC example](../examples/spatial_comments.py).

### Saving and recovering comments

Comments are written immediately to `<model>.FCStd.comments.json`. Keep this file
with the model when copying or sharing it. Before the first save, the addon uses
a unique document ID under `freecad_mcp_comments/` in FreeCAD's user data.
The first save transfers those comments. **Save As** copies them and preserves
the original. **Save a Copy** copies only the model. If a destination comment
file already exists, the addon keeps both files. Check the Report view, move
the conflicting file aside, and save again. Repair unreadable JSON or restore
a missing file before syncing.

**Sync Spatial Comments** restores markers from the comment file. The markers
are annotations with no solid geometry. Removing an annotation from the model
tree or using FreeCAD Undo leaves the comment file intact. To delete a comment
permanently, right-click its marker in the MCP workbench tree and choose
**Spatial Comment → Delete Spatial Comment**, or use `delete_spatial_comment`.

## FEM analysis

`run_fem_analysis` runs the CalculiX solver on an existing `Fem::FemAnalysis`
container. It auto-creates a `SolverCcxTools` if the analysis has none and returns
max von Mises stress, max/min displacement, node count, and the solver's working
directory. The default `timeout` is 600 seconds.

The reply includes `solver_object`, the new `result_objects`, and
`applied_loads` (forces in N with faces and direction, pressures in MPa, fixed
faces). Loads are captured inside the same GUI operation as the solve, after
recomputation. If a supported load cannot be read, the solve stops with an error.

Set `ConstraintForce.Force` with an explicit unit, e.g. `"1000 N"`.
`create_object` and `edit_object` reject unitless force values. Existing documents
and `execute_code` retain FreeCAD's native units: `Force = 1000` means **1 N**, not
1000 N. Always check the returned loads when interpreting stress and displacement.
This summary covers force, pressure and fixed constraints, not every FEM load type.
The force follows the loaded face's normal unless `Direction` links an edge or
face, e.g. `{"object_name": "Beam", "edge": "Edge3"}`. `Reversed` flips it.

The addon reuses the existing CalculiX solver and imports each solve's results
once. Its working directory is isolated per call; only new mechanical results
are returned. Existing results in the selected analysis are purged before solving.

See [`examples/cantilever_fem.py`](../examples/cantilever_fem.py) for an end-to-end
example, including geometry, material, mesh, constraints, and an analytical
comparison. For long analyses, configure the client to allow the
[queue and execution timeout budgets](execution.md#gui-dispatch-timeouts).

## Property and error contracts

For `Placement.Rotation.Axis`, supply an object with finite numeric `x`, `y`
and `z` components. Missing components are zero, so `{"x": 1}` rotates about X.
An omitted, empty or all-zero axis defaults to Z. Invalid axes such as `null`
or an array cause the operation to fail.

Rotation angles in property input and output are in degrees (protocol 2).
Dictionaries and null values retain their JSON types. Object links use internal
object names; subelement links use `[object_name, [subelement, ...]]`.
Object query results preserve integers outside XML-RPC's signed 32-bit range
as exact decimal strings; in-range integers remain numbers.

Missing documents and objects are errors, not empty query results. Failed edits
roll back their transaction, including when undo was initially disabled. A failed
rollback explicitly reports that changes may remain. Creation failures remove
new objects; objects created successfully but invalid after recompute remain
available for inspection as reported in the error.

Mesh creation rejects unknown properties and requires a successful mesher run
with nonempty elements. Mesh `Shape` links and legacy `Part`/`ElementSizeMax/Min`
aliases are accepted by both creation and editing.

`get_task_status(task_id)` retrieves a GUI operation after a timeout without
waiting for the GUI. Omit the ID to list pending and recently completed tasks.
In recorded results, integers outside XML-RPC's signed 32-bit range are returned
as exact decimal strings so they cannot prevent status polling.
See [execution lifecycle and outcomes](execution.md#listener-readiness-and-operation-outcomes).
