# Restricted mode

[Back to README](../README.md) · [Configuration](configuration.md)

The default **trusted mode** keeps the existing tools, including Python execution.
Choose **restricted mode** when an MCP client should use a small set of typed CAD
operations. It is enforced by the FreeCAD addon as well as the MCP server.

## Enable on both sides

Update both the MCP server and `addon/FreeCADMCP` to a version supporting RPC
protocol 6 or later. Stop the RPC listener before changing its configuration.
Spatial comments require protocol 7 or later and are available only in trusted mode.

In FreeCAD's user application data directory (shown by
`FreeCAD.getUserAppDataDir()` in its Python console), edit
`freecad_mcp_settings.json`. Preserve your other settings and add:

```json
{
  "restricted_mode": true,
  "project_roots": ["/absolute/path/to/cad-project"]
}
```

Paths belong to the **FreeCAD host**, not the MCP host or container. Each root
must be an existing absolute directory. Windows paths can use forward slashes,
for example `C:/Users/me/cad-project`. An empty list allows only new unsaved
documents created by this restricted listener. Restart the RPC listener.

Start the MCP server with:

```sh
freecad-mcp --restricted
```

Alternatively, set `FREECAD_MCP_RESTRICTED=1` in **both processes' environments**.
The addon also accepts `FREECAD_MCP_PROJECT_ROOTS` as a JSON array of absolute
directory paths. These environment variables override the corresponding addon
settings. Only `0` and `1` are valid mode values; invalid policy settings stop
listener startup. An unreadable settings file is an error, not a fallback to
trusted mode.

`get_rpc_status` reports `access_policy.mode`, `policy_version` and the canonical
project roots. A restricted MCP client uses a dedicated RPC endpoint on every
CAD call, so a trusted or older addon rejects the call before performing it.
Selecting `--restricted` alone does not reconfigure the addon. Configure both
sides; an unrestricted MCP server would still expose its separate local headless
tool even when the addon is restricted.

## Available operations

| Operation | Restricted behavior |
| --- | --- |
| Create/list documents | Creates managed scratch documents; lists only documents in scope |
| Create/edit/delete objects | Native `Part::Box`, `Part::Cylinder`, `Part::Cone`, `Part::Sphere`, `Part::Torus` |
| Object properties | Numeric dimensions/angles, `Label`, and structured `Placement` (`Base`, `Rotation`) |
| Read objects and views | Only documents in scope; screenshots require the displayed document to be in scope |
| RPC/task status | Health plus late mutation results belonging to this listener |
| Python, including async and headless | Disabled and hidden from MCP discovery |
| FEM, parts library, reload, spatial comments | Disabled and hidden from MCP discovery |

Dimensions and angles must be finite numbers with absolute value at most
1,000,000; dimensions cannot be negative. Unit-expression strings, arbitrary
properties, `ViewObject`, Python proxies and expression changes are unavailable.
Document/object names use letters, digits and underscores, begin with a letter
or underscore, and have at most 100 characters. Labels have at most 200 characters.

Before a mutation, every object in that document must be one of the supported
native primitives without a Python proxy or expressions. This avoids triggering
other document features during recompute. A saved document must resolve inside a
configured root; traversal and symlinks escaping it are rejected. The mode does
not open, reload, import, save or export files. Open trusted project files manually
in FreeCAD. Unsaved documents created before listener startup are excluded;
restarting the listener also clears its managed scratch-document list.

## Scope of protection

This restricts the MCP/RPC interface; it is **not an operating-system sandbox**.
FreeCAD, installed addons, macros, document observers and native libraries retain
the privileges of the user running FreeCAD. Use trusted documents and addons.
Run FreeCAD under a separate OS account or container with filesystem restrictions
if process-level confinement is required. Project roots scope the documents this
interface may access; they do not confine every filesystem access by FreeCAD.

Authentication, loopback defaults and IP restrictions remain applicable. Do not
expose the listener publicly because restricted mode is enabled. To return to
trusted mode, stop the listener, set `restricted_mode` to `false` (or the addon
environment override to `0`), restart it, and start the MCP server without
`--restricted` or `FREECAD_MCP_RESTRICTED=1`.
