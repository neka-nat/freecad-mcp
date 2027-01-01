# Configuration

For optional document and tool restrictions, see [Restricted mode](restricted-mode.md).
The default trusted mode retains Python execution.

[Back to README](../README.md) · [Installation](installation.md) · [Tools](tools.md)

## Auto-start RPC server

By default, the RPC server must be started manually each time FreeCAD opens. To
start it automatically:

1. Switch to the **MCP Addon** workbench and open the **FreeCAD MCP** menu.
2. Check **Auto-Start Server**.

The setting is saved to `freecad_mcp_settings.json` and persists across sessions.
On the next FreeCAD launch, the RPC server starts automatically once the
application finishes loading. Uncheck **Auto-Start Server** in the same menu to
disable it.

## Multiple FreeCAD instances and RPC ports

The addon listens on TCP port 9875 by default. To control multiple independent
FreeCAD processes on the same machine, launch each with a different
`FREECAD_MCP_RPC_PORT` environment variable (an integer from 1 to 65535).
The variable must be set in the **FreeCAD process**, not only in the MCP client.
It applies to both manual and automatic RPC server startup.

For example, on macOS, launch a separate FreeCAD process from a terminal
(the path may vary with your installation):

```bash
FREECAD_MCP_RPC_PORT=9876 /Applications/FreeCAD.app/Contents/MacOS/FreeCAD
```

Use matching addon and MCP server versions that support RPC port configuration.
When testing this feature from source, run the patched MCP CLI rather than an
older published package. Start the RPC server in each instance and pair each
listener with a separate MCP server entry using the matching `--rpc-port`:

```json
{
  "mcpServers": {
    "freecad_a": {
      "command": "uvx",
      "args": ["freecad-mcp", "--rpc-port", "9875"]
    },
    "freecad_b": {
      "command": "uvx",
      "args": ["freecad-mcp", "--rpc-port", "9876"]
    }
  }
}
```

The MCP server defaults to port 9875 if `--rpc-port` is omitted. Invalid port
values are rejected rather than silently falling back to the default.
`--rpc-port` selects the addon connection; it is not the HTTP transport's
`--listen-port`. Existing authentication and remote access settings still apply.
Each MCP entry controls one FreeCAD process; select the matching entry when
working on a project. FreeCAD preferences may still be shared across processes.
Avoid editing the same saved document in multiple instances.

## Text feedback and screenshots

Pass `--only-text-feedback` to omit optional screenshots from tool feedback and
reduce token use:

```json
{
  "mcpServers": {
    "freecad": {
      "command": "uvx",
      "args": ["freecad-mcp", "--only-text-feedback"]
    }
  }
}
```

You can also control optional screenshots per call with `include_screenshot`
and `view_name`. The global flag takes precedence over `include_screenshot`.
See [screenshot options](tools.md#screenshot-options) for the applicable tools
and the explicit `get_view` tool.

### NVIDIA / Hyprland screenshot fallback

Screenshots normally use FreeCAD's renderer, with a fallback to the active
OpenGL viewport when the rendered image is flat. Other desktop windows are
not captured by default.

If those paths produce black or corrupted images under NVIDIA + Hyprland,
start **FreeCAD itself** with `FREECAD_MCP_ALLOW_SCREEN_CAPTURE=1` to opt into
the `hyprctl` / `grim` screen-capture fallback. This requires Qt 6/PySide6 and
both commands on PATH. Bring FreeCAD's 3D view to the front and keep its viewport
unobscured. The fallback requires a unique window matching FreeCAD's PID and
application class, verifies the active window and capture bounds, rejects
overlapping windows/top-layer surfaces, and checks again after capture. It does
not raise or focus another window automatically; failed checks use the renderer.

This opt-in captures composited desktop pixels. A transient overlay can race
the checks, so leave it disabled when screen contents must remain private.

## Remote connections

By default, the RPC server listens on `localhost` and does not accept remote
connections. To control FreeCAD from another machine on your network, configure
both the addon and the MCP client.

Unless you [set an auth token](#3-require-an-auth-token), the RPC server has no
authentication, and it never encrypts traffic. Any program that can reach the
port from an allowed address can call every tool, including `execute_code`,
which runs arbitrary Python inside FreeCAD with your user's permissions. Set a
token whenever remote connections are on, allow only machines you trust, keep
the list as narrow as possible, and prefer an [SSH tunnel](#alternative-ssh-tunnel)
on networks you do not control. Whatever the settings, the server refuses
requests sent by web browsers, so a web page cannot call it.

### 1. Enable remote connections in FreeCAD

In the **FreeCAD MCP** toolbar:

1. Check **Remote Connections**. On the next server restart, the RPC server binds
   to `0.0.0.0` (all interfaces). It only accepts connections from the IP addresses
   or IPv4 CIDR subnets configured in **Allowed IPs**, which defaults to `127.0.0.1`.
2. Click **Configure Allowed IPs** and enter a comma-separated list of allowed
   client IP addresses or IPv4 CIDR subnets, for example:

   ```text
   192.168.1.100, 10.0.0.0/24
   ```

   Invalid entries are rejected with an error dialog.
3. Restart the RPC server after changing these settings.

### 2. Point the MCP server at the remote host

Pass `--host` with the IP address or hostname of the machine running FreeCAD:

```json
{
  "mcpServers": {
    "freecad": {
      "command": "uvx",
      "args": ["freecad-mcp", "--host", "192.168.1.100"]
    }
  }
}
```

The `--host` value is validated on startup and must be a valid IPv4 address
or hostname resolving to IPv4. The addon listener does not support IPv6. Restart your MCP client after updating its configuration.

`--host` selects the GUI RPC host. [Headless execution](execution.md#headless-execution)
runs on the machine hosting the MCP server, so its file paths must be accessible
there.

### 3. Require an auth token

In the **FreeCAD MCP** toolbar, click **Set Auth Token** and enter a long random
value, such as the output of
`python -c "import secrets; print(secrets.token_urlsafe(32))"`. Restart the RPC
server. From then on, it answers only requests that carry the token. Clear the
field to turn authentication off again.

Give the MCP server the same token in the `FREECAD_MCP_TOKEN` environment
variable:

```json
{
  "mcpServers": {
    "freecad": {
      "command": "uvx",
      "args": ["freecad-mcp", "--host", "192.168.1.100"],
      "env": { "FREECAD_MCP_TOKEN": "<the token set in FreeCAD>" }
    }
  }
}
```

`--auth-token <token>` works too, but other users of the machine can read
command-line arguments in the process list. The token travels unencrypted, so
on a network you do not control, use the SSH tunnel below instead.

### Alternative: SSH tunnel

To reach FreeCAD on another machine without opening the port to the network,
leave **Remote Connections** off and forward the port over SSH from the machine
that runs the MCP server:

```bash
ssh -N -L 9875:localhost:9875 user@freecad-host
```

Keep the MCP server on its default `--host localhost`. With remote connections
off, the RPC server only answers requests addressed to `localhost` or a
loopback address such as `127.0.0.1`. For custom XML-RPC clients, send one
`Content-Type` field (`text/xml` or `application/xml`) and a single `Host` field
with an optional numeric port from 1 to 65535. HTTP/1.0 clients may omit
`Host`. Requests with an `Origin` field are refused.

## HTTP and SSE transports

By default the MCP server speaks stdio and the MCP client launches it. To run it
as a long-lived HTTP service instead (for example in a container):

```bash
freecad-mcp --transport streamable-http          # http://127.0.0.1:8000/mcp
freecad-mcp --transport sse                      # http://127.0.0.1:8000/sse
```

`streamable-http` is preferred; `sse` is deprecated in the MCP specification.
Use `--listen-host` and `--listen-port` to change the address. These options are
separate from `--host` and `--rpc-port`, which select the FreeCAD RPC server the MCP server connects to.

The MCP server can call `execute_code`, so exposure is guarded:

- It listens on `127.0.0.1` by default.
- Listening on any non-loopback address (such as `0.0.0.0`) is refused unless a
  bearer token is set with the `FREECAD_MCP_LISTEN_TOKEN` environment variable
  (preferred) or `--listen-token`. Clients send `Authorization: Bearer <token>`.
  This token is separate from `FREECAD_MCP_TOKEN`, which authenticates to the
  FreeCAD RPC server.
- A token can also be set on loopback to require it from local clients.
- DNS-rebinding protection is always on: requests whose `Host` header is not a
  loopback name are rejected with 421. Add names with `--allowed-host HOST[:PORT]`.

### Running in a container

See the [Docker guide](docker.md) for build and run commands. With `--network host` the defaults need no extra flags. With bridge networking the server has to bind `0.0.0.0`, so
it requires `FREECAD_MCP_LISTEN_TOKEN` by default. `--allow-insecure-remote` (or
`FREECAD_MCP_ALLOW_INSECURE_REMOTE=1`) skips that requirement. Only use it when the
published port is restricted to the host's loopback (`-p 127.0.0.1:8000:8000`).
`execute_code_headless` is unavailable in the image because it has no FreeCAD.
