# Installation

[Back to README](../README.md) · [Configuration](configuration.md)

Install FreeCAD and [uv / uvx](https://docs.astral.sh/uv/guides/tools/) before
setting up the addon and MCP client. The MCP server requires Python 3.12 or later.

The two components use separate Python environments. The addon runs inside
FreeCAD with its bundled Python (which can be Python 3.11); the external MCP
server runs with Python 3.12 or later, supplied by `uv` or a separate installation.
Do not install the `freecad-mcp` package into FreeCAD's bundled Python.

On Windows, you can [install uv and uvx with WinGet](https://docs.astral.sh/uv/getting-started/installation/)
using `winget install --id=astral-sh.uv -e`.

## Install the addon

```bash
git clone https://github.com/neka-nat/freecad-mcp.git
cd freecad-mcp
```

Copy the `addon/FreeCADMCP` directory into the addon directory for your FreeCAD
installation. The resulting directory should be `Mod/FreeCADMCP`.

For installations that keep the whole repository, FreeCAD reads the root
`package.xml` and loads the workbench from `addon/FreeCADMCP`. Keep that layout
intact. Use one installation method per profile to avoid loading two copies.
Publication in the [FreeCAD Addon Index](https://www.freecad.org/dev/academy/guides/indexed/)
requires a separate review.

### Addon directory

| Platform / installation | Directory |
| --- | --- |
| Windows, FreeCAD 1.1 | `%APPDATA%\FreeCAD\v1-1\Mod\` |
| Windows, older unversioned installations | `%APPDATA%\FreeCAD\Mod\` |
| macOS, FreeCAD 1.1 | `~/Library/Application Support/FreeCAD/v1-1/Mod/` |
| macOS, FreeCAD 1.0 | `~/Library/Application Support/FreeCAD/v1-0/Mod/` |
| Linux, Ubuntu | `~/.FreeCAD/Mod/` |
| Linux, Snap | `~/snap/freecad/common/Mod/` |
| Linux, Debian | `~/.local/share/FreeCAD/Mod/` |
| Linux, Arch / CachyOS (FreeCAD 1.1 from `extra/freecad`) | `~/.local/share/FreeCAD/v1-1/Mod/` |
| Linux, Flatpak | `~/.var/app/org.freecad.FreeCAD/data/FreeCAD/v1-1/Mod/` |

Paths depend on the FreeCAD version and packaging. To find the user addon
directory for the running installation, open **View → Panels → Python console**
in FreeCAD and run:

```python
import os
print(os.path.join(FreeCAD.getUserAppDataDir(), "Mod"))
```

For a manual copy on Windows, check that `FreeCADMCP\InitGui.py` is directly
under `Mod`, for example `%APPDATA%\FreeCAD\v1-1\Mod\FreeCADMCP\InitGui.py`.
Avoid adding a second `FreeCADMCP` directory level. If the
workbench is missing after restarting FreeCAD, open **View → Panels → Report view**
and inspect addon import errors.

### Copy commands

Run the commands for your installation from the cloned repository.

**Windows, FreeCAD 1.1 (PowerShell)**

Close FreeCAD before updating. Create the destination folder first so that
the same commands work for a fresh installation and an update.

```powershell
$mod = "$env:APPDATA\FreeCAD\v1-1\Mod"
$addon = Join-Path $mod 'FreeCADMCP'
New-Item -ItemType Directory -Force -Path $addon -ErrorAction Stop | Out-Null
Copy-Item -Path '.\addon\FreeCADMCP\*' -Destination $addon -Recurse -Force -ErrorAction Stop
Test-Path -LiteralPath "$addon\InitGui.py" -PathType Leaf
```

The last command should return `True`. If `Mod` itself is missing,
`Copy-Item -Recurse addon\FreeCADMCP $mod` can put the files directly
under `Mod` and leave FreeCAD unable to find the workbench. For older
unversioned installations, use `$mod = "$env:APPDATA\FreeCAD\Mod"`.

Ubuntu:

```bash
mkdir -p ~/.FreeCAD/Mod/
cp -r addon/FreeCADMCP ~/.FreeCAD/Mod/
```

Debian:

```bash
mkdir -p ~/.local/share/FreeCAD/Mod/
cp -r addon/FreeCADMCP ~/.local/share/FreeCAD/Mod/
```

Arch / CachyOS, FreeCAD 1.1 from `extra/freecad`:

```bash
mkdir -p ~/.local/share/FreeCAD/v1-1/Mod/
cp -r addon/FreeCADMCP ~/.local/share/FreeCAD/v1-1/Mod/
```

Flatpak:

```bash
mkdir -p ~/.var/app/org.freecad.FreeCAD/data/FreeCAD/v1-1/Mod/
cp -r addon/FreeCADMCP ~/.var/app/org.freecad.FreeCAD/data/FreeCAD/v1-1/Mod/
```

macOS, FreeCAD 1.1:

```bash
mkdir -p ~/Library/Application\ Support/FreeCAD/v1-1/Mod/
cp -r addon/FreeCADMCP ~/Library/Application\ Support/FreeCAD/v1-1/Mod/
```

### Automated install and update

`scripts/install_addon.sh` (Linux) and `scripts/install_addon.bat` (Windows)
automate the copy above. Rather than hardcoding a path from the table, they ask
FreeCAD itself for the running installation's addon directory
(`os.path.join(FreeCAD.getUserAppDataDir(), "Mod")`), so version-scoped layouts
such as `v1-1` need no manual lookup.

Both scripts locate headless FreeCAD, report the FreeCAD version and addon
directory they found, refuse to run while FreeCAD is open, fetch
`addon/FreeCADMCP` from this repository, and back up any existing install before
replacing it. A failed or partial copy is rolled back to that backup.

Linux:

```bash
./scripts/install_addon.sh
```

Windows, from Command Prompt or PowerShell:

```bat
scripts\install_addon.bat
```

Install from a specific branch or tag with `-b`, to match the `freecad-mcp`
package you have installed:

```bash
./scripts/install_addon.sh -b v0.1.24
```

```bat
scripts\install_addon.bat -b v0.1.24
```

Snap, AppImage, or a custom installation may not be findable automatically. On
Linux, pass the command that starts headless FreeCAD with `-c`:

```bash
./scripts/install_addon.sh -c "snap run --command=freecadcmd freecad"
```

On Windows, pass the path to `FreeCADCmd.exe`:

```bat
scripts\install_addon.bat "C:\Program Files\FreeCAD 1.1\bin\FreeCADCmd.exe"
```

Both scripts update **only the addon**. The `freecad-mcp` package is a separate
install and has to be kept current separately, for example with
`uvx freecad-mcp@latest` or `pip install -U freecad-mcp`. The addon and the
package are versioned independently, so keep both current.

Installing through FreeCAD's AddOn Manager is not supported yet, because it
needs a `package.xml`; that is tracked in
[#104](https://github.com/neka-nat/freecad-mcp/issues/104).

## Start the RPC server

Restart FreeCAD after installing the addon, then select **MCP Addon** from the
workbench list.

![MCP Addon in the workbench list](../assets/workbench_list.png)

Click **Start RPC Server** in the **FreeCAD MCP** toolbar.

![Start RPC Server toolbar button](../assets/start_rpc_server.png)

The command displays its result in the status bar and Report View. A successful
start includes the listening address, port, and FreeCAD process ID; by default
the address is `127.0.0.1:9875`. Startup errors include the exception, such as an
address already in use. A failed start releases its listener so you can retry
after correcting the cause.

Examples from a Linux smoke test: [successful startup](../assets/rpc-startup-success.png)
and [reported startup failure](../assets/rpc-startup-error.png).

The server starts manually by default. See [auto-start configuration](configuration.md#auto-start-rpc-server)
to enable it on subsequent launches.

### Keep the addon and server in sync

The addon and the `freecad-mcp` package are updated separately. On first
connection the MCP server compares its protocol version with the addon's. If the
addon is older, newer, or predates version reporting, the next tool reply starts
with a warning that says which side to update, and `get_rpc_status` reports it
under `version_check`. After updating the addon, restart FreeCAD.

### Verify the connection on Windows

Check the listening port in PowerShell:

```powershell
Test-NetConnection -ComputerName 127.0.0.1 -Port 9875
```

A successful TCP check only shows that something is listening. To verify that
it is the FreeCAD XML-RPC server, run this from an external Python 3.12
installation in PowerShell or Command Prompt:

```powershell
py -3.12 -c "import socket, xmlrpc.client; socket.setdefaulttimeout(5); s = xmlrpc.client.ServerProxy('http://127.0.0.1:9875'); print(s.ping()); print(s.get_rpc_status())"
```

`ping()` should print `True`; the status result includes GUI-dispatch health.
If the port is closed, start the addon server and check Report View. If the
port is open but the RPC check fails, check for another process using port 9875.
For remote installations, also check the [allowed IP configuration](configuration.md#remote-connections).

To inspect the listener directly from FreeCAD's Python console:

```python
from rpc_server import rpc_server as bridge
print(bridge.rpc_server_instance.server_address if bridge.rpc_server_instance else "RPC server stopped")
```

## Connect an MCP client

Use the [Claude Desktop configuration in the quick start](../README.md#2-connect-claude-desktop)
to run the published package with `uvx`. For remote FreeCAD installations, see
[remote connections](configuration.md#remote-connections).

Use `uvx freecad-mcp --version` to print the MCP server package version and
exit without connecting to FreeCAD. To check the addon loaded in FreeCAD,
use the `get_rpc_status` tool after starting the RPC listener.

### Windows client launch troubleshooting

First confirm that the external server can start with `uvx freecad-mcp --help`.
The MCP server communicates with its client over standard input/output. Port
9875 is the addon's XML-RPC endpoint, so do not configure an HTTP/SSE MCP client
to connect directly to that port.

Some Windows clients report `EFTYPE` / `uv_spawn` when launching the Python
entrypoint executable. A [reported workaround](https://github.com/neka-nat/freecad-mcp/issues/140)
is to launch it through `cmd`:

```json
["cmd", "/c", "freecad-mcp"]
```

Use the absolute path to `freecad-mcp.exe` if it is not on the client's `PATH`,
and adapt this command array to your client's configuration format. This is a
client-specific workaround, not a requirement for all Windows clients.

After connecting, ask the client to create a new document with a small
`Part::Box`. Confirm that the box appears in FreeCAD and that `list_documents`
and `get_objects` return it. The addon provides CAD tools; an external MCP client
is still responsible for the conversation and model's tool-calling loop.

### Run from source

For development, install the pinned environment and check the CLI from the cloned
repository:

```bash
uv sync
uv run freecad-mcp --version
uv run freecad-mcp --help
```

Configure Claude Desktop to use your checkout. Replace `/path/to/freecad-mcp/`
with its absolute path:

```json
{
  "mcpServers": {
    "freecad": {
      "command": "uv",
      "args": [
        "--directory",
        "/path/to/freecad-mcp/",
        "run",
        "freecad-mcp"
      ]
    }
  }
}
```

Restart Claude Desktop after changing its configuration. When changing addon
code, copy the updated `addon/FreeCADMCP` directory into FreeCAD's addon directory
and restart FreeCAD as well.

### Update the release version

The Python build and the installed addon read the release version from
`addon/FreeCADMCP/package.xml`. The root `package.xml` mirrors its version and
date for the Addon Manager. Each manifest has its own workbench path.

Run the following commands from the repository root, replacing `0.1.35` with
the next release version.

```bash
uv run --no-project python scripts/bump_version.py 0.1.35
uv run --locked python scripts/bump_version.py --check
uv run --locked pytest -q
uv build
```

The first command checks both manifests and `server.json` before updating
their release fields. It accepts increasing `X.Y.Z` versions. Repeating the
current version leaves matching files unchanged. If a write fails, the script
attempts to restore earlier files and identifies any that need manual recovery.
The `--check` command also verifies the installed package version.
There are no version literals to update in
`pyproject.toml`, Python modules, or `uv.lock`. uv tracks `package.xml` as a cache
input, so the next `uv run` or `uv sync` refreshes the installed metadata.

Copy the entire `addon/FreeCADMCP` directory, including `package.xml`, when
installing the addon. `PROTOCOL_VERSION` remains separate from release numbering;
change it on both sides when the RPC contract changes as described in the
version modules. Protocol 2 uses degrees for serialized rotations, preserves JSON
property types, and adds document-scoped screenshots. Update both components
together; protocol 1 and 2 serialize rotations differently.

Protocol 3 adds generation-scoped dispatch, GUI task history, explicit mutation
outcomes and exclusive shared-script admission. Update the server and addon
together; overlapping scripts now return `SCRIPT_BUSY` instead of racing.

Protocol 4 requires process-qualified string task IDs. Protocol 3 revisions used
both integer and string IDs without distinguishing their compatibility. Update
both components together so late results remain pollable. Treat task IDs as
opaque strings and pass them back unchanged.
