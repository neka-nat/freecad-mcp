"""Spatial comment tools follow upstream's MCP error and version-notice contract."""

import json
from unittest.mock import Mock

import pytest
from mcp.types import CallToolResult

from freecad_mcp import server
from freecad_mcp.freecad_client import FreeCADConnection
from freecad_mcp.server_state import ServerState


@pytest.mark.parametrize(
    ("tool_name", "rpc_method", "args"),
    [
        ("create_spatial_comment", "create_spatial_comment", ("Doc", "Check hole")),
        ("list_spatial_comments", "list_spatial_comments", ("Doc",)),
        (
            "propose_spatial_comment_resolution",
            "update_spatial_comment",
            ("Doc", "comment-1", "Adjusted hole"),
        ),
        ("delete_spatial_comment", "delete_spatial_comment", ("Doc", "comment-1")),
        ("get_current_selection_anchor", "get_current_selection_anchor", ("Doc",)),
    ],
)
@pytest.mark.parametrize("outcome", ["success", "failure", "exception"])
def test_spatial_comment_tool_result(
    monkeypatch: pytest.MonkeyPatch,
    tool_name: str,
    rpc_method: str,
    args: tuple[str, ...],
    outcome: str,
) -> None:
    connection = Mock(spec=FreeCADConnection)
    connection.check_addon_version.return_value = "addon is old"
    payload: dict[str, bool | str] = {"success": outcome == "success"}
    if outcome == "failure":
        payload.update(task_id="pending-comment", mutation_outcome="unknown")
    if outcome == "exception":
        getattr(connection, rpc_method).side_effect = ConnectionError("RPC unavailable")
    else:
        if outcome == "failure":
            payload["error"] = "Document not found"
        getattr(connection, rpc_method).return_value = payload
    connection.get_active_screenshot.return_value = "cG5n"
    monkeypatch.setattr(
        server,
        "state",
        ServerState(freecad_connection=connection, version_notice="addon is old"),
    )

    result = getattr(server, tool_name)(None, *args)

    if outcome == "success":
        assert not isinstance(result, CallToolResult)
        content = result
    else:
        assert isinstance(result, CallToolResult)
        assert result.model_dump(by_alias=True)["isError"] is True
        content = result.content
        connection.get_active_screenshot.assert_not_called()
    assert content[0].text == "Warning: addon is old"
    assert server.state.version_notice is None
    if outcome == "exception":
        assert "RPC unavailable" in content[1].text
    else:
        assert json.loads(content[1].text) == payload
    if tool_name == "create_spatial_comment" and outcome == "success":
        assert content[2].type == "image"
        assert content[2].data == "cG5n"
        connection.get_active_screenshot.assert_called_once_with(
            "Isometric", doc_name="Doc"
        )


def test_optional_screenshot_failure_preserves_created_comment(monkeypatch) -> None:
    connection = Mock(spec=FreeCADConnection)
    connection.check_addon_version.return_value = None
    payload = {"success": True, "comment": {"id": "comment-1"}}
    connection.create_spatial_comment.return_value = payload
    connection.get_active_screenshot.side_effect = RuntimeError("No view")
    monkeypatch.setattr(server, "state", ServerState(freecad_connection=connection))

    result = server.create_spatial_comment(None, "Doc", "Check hole")

    assert not isinstance(result, CallToolResult)
    assert json.loads(result[0].text) == payload
    connection.create_spatial_comment.assert_called_once()


@pytest.mark.parametrize("outcome", ["exception", "failure", "success"])
def test_optional_thumbnail_does_not_turn_creation_into_an_error(
    monkeypatch: pytest.MonkeyPatch, outcome: str,
) -> None:
    connection = Mock(spec=FreeCADConnection)
    connection.check_addon_version.return_value = None
    connection.create_spatial_comment.return_value = {
        "success": True, "comment": {"id": "one"}, "sidecar_path": "Doc.FCStd.comments.json",
    }
    connection.get_active_screenshot.return_value = "cG5n"
    if outcome == "exception":
        connection.update_spatial_comment.side_effect = ConnectionError("lost connection")
    else:
        connection.update_spatial_comment.return_value = {"success": outcome == "success"}
    monkeypatch.setattr(server, "state", ServerState(freecad_connection=connection))
    result = server.create_spatial_comment(
        None, "Doc", "Check depth", capture_thumbnail=True, include_screenshot=False,
    )
    assert not isinstance(result, CallToolResult) and len(result) == 1
    payload = json.loads(result[0].text)
    assert payload["success"] and payload["comment"]["id"] == "one"
    assert payload["sidecar_path"] == "Doc.FCStd.comments.json"
    assert payload["thumbnail_saved"] is (outcome == "success")
    connection.create_spatial_comment.assert_called_once()
    connection.update_spatial_comment.assert_called_once_with(
        "Doc", "one", {"thumbnail_png_base64": "cG5n"},
    )
