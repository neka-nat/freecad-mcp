"""RPC port configuration for independent FreeCAD processes."""

import types
from unittest.mock import Mock

import pytest

from freecad_mcp import server
from freecad_mcp.server_state import ServerState
from test_rpc_handlers import rpc_module


@pytest.mark.parametrize("args, expected", [
    ([], 9875),
    (["--rpc-port", "9876"], 9876),
    (["--rpc-port", "1"], 1),
    (["--rpc-port", "65535"], 65535),
])
def test_cli_uses_selected_rpc_endpoint(
    monkeypatch: pytest.MonkeyPatch, args: list[str], expected: int,
) -> None:
    monkeypatch.setattr(server, "state", ServerState())
    monkeypatch.setenv("FREECAD_MCP_RESTRICTED", "0")
    monkeypatch.delenv("FREECAD_MCP_TOKEN", raising=False)
    monkeypatch.setattr("sys.argv", ["freecad-mcp", "--host", "127.0.0.1", *args])
    monkeypatch.setattr(server.mcp, "run", Mock())
    connection = Mock()
    connection.ping.return_value = True
    connection.check_addon_version.return_value = None
    factory = Mock(return_value=connection)
    monkeypatch.setattr(server, "FreeCADConnection", factory)

    server.main()
    assert server.get_freecad_connection() is connection
    factory.assert_called_once_with(host="127.0.0.1", port=expected, token=None)


@pytest.mark.parametrize("value", ["0", "-1", "65536", "not-a-port", "1.5", ""])
def test_cli_rejects_invalid_rpc_port(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setattr("sys.argv", ["freecad-mcp", "--rpc-port", value])
    run = Mock()
    monkeypatch.setattr(server.mcp, "run", run)
    with pytest.raises(SystemExit) as exc:
        server.main()
    assert exc.value.code == 2
    run.assert_not_called()


def test_rpc_port_is_independent_of_http_listener(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server, "state", ServerState())
    monkeypatch.setenv("FREECAD_MCP_RESTRICTED", "0")
    monkeypatch.delenv("FREECAD_MCP_LISTEN_TOKEN", raising=False)
    monkeypatch.setattr("sys.argv", [
        "freecad-mcp", "--transport", "streamable-http", "--rpc-port", "9876",
        "--listen-port", "8001",
    ])
    run_http = Mock()
    monkeypatch.setattr(server, "run_http", run_http)
    server.main()
    assert server.state.rpc_port == 9876
    assert run_http.call_args.args[3] == 8001


class BindAttempt(Exception):
    """Stop before binding a real socket while observing the selected address."""


@pytest.mark.parametrize("value, explicit, expected", [
    (None, None, 9875),
    ("9876", None, 9876),
    ("1", None, 1),
    ("65535", None, 65535),
    ("invalid", 9877, 9877),
    ("9876", 0, 0),
])
def test_addon_uses_selected_rpc_port(
    rpc_module: types.ModuleType, monkeypatch: pytest.MonkeyPatch,
    value: str | None, explicit: int | None, expected: int,
) -> None:
    if value is None:
        monkeypatch.delenv("FREECAD_MCP_RPC_PORT", raising=False)
    else:
        monkeypatch.setenv("FREECAD_MCP_RPC_PORT", value)
    bind = Mock(side_effect=BindAttempt)
    monkeypatch.setattr(rpc_module, "FilteredXMLRPCServer", bind)
    with pytest.raises(BindAttempt):
        if explicit is None:
            rpc_module.start_rpc_server()
        else:
            rpc_module.start_rpc_server(port=explicit)
    assert bind.call_args.args[0] == ("127.0.0.1", expected)
    assert rpc_module.rpc_server_instance is None
    assert rpc_module._listener_state == "stopped"


@pytest.mark.parametrize("value", ["0", "-1", "65536", "bad", "1.5", ""])
def test_addon_rejects_invalid_port_before_binding(
    rpc_module: types.ModuleType, monkeypatch: pytest.MonkeyPatch, value: str,
) -> None:
    monkeypatch.setenv("FREECAD_MCP_RPC_PORT", value)
    bind = Mock()
    monkeypatch.setattr(rpc_module, "FilteredXMLRPCServer", bind)
    with pytest.raises(ValueError, match="FREECAD_MCP_RPC_PORT"):
        rpc_module.start_rpc_server()
    bind.assert_not_called()
    assert rpc_module.rpc_server_instance is None
    assert rpc_module._listener_state == "stopped"
