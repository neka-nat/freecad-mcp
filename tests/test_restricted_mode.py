"""Owner-enforced policy, raw RPC bypass attempts and MCP admission."""
import asyncio
import importlib.util
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from xmlrpc.client import Fault

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from freecad_mcp import server
from freecad_mcp.freecad_client import FreeCADConnection
from freecad_mcp.server_state import ServerState
from test_rpc_handlers import rpc_module
from test_rpc_concurrency import client, running_server
from rpc_server.access_policy import AccessPolicy


def test_document_scope_resolves_symlinks_and_tracks_unsaved_identity(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    inside = root / "part.FCStd"
    inside.touch()
    outside = tmp_path / "private.FCStd"
    outside.touch()
    policy = AccessPolicy.from_settings({"restricted_mode": True, "project_roots": [str(root)]})
    assert policy.can_access(SimpleNamespace(FileName=str(inside)))
    assert not policy.can_access(SimpleNamespace(FileName=str(outside)))
    assert not policy.can_access(SimpleNamespace(FileName=str(root / ".." / outside.name)))
    scratch = SimpleNamespace(FileName="", Name="Scratch")
    assert not policy.can_access(scratch)
    policy.created.append(scratch)
    assert policy.can_access(scratch)
    assert not policy.can_access(SimpleNamespace(FileName="", Name="Scratch"))
    try:
        (root / "escape.FCStd").symlink_to(outside)
    except OSError:
        pytest.skip("symlinks require a Windows privilege")
    assert not policy.can_access(SimpleNamespace(FileName=str(root / "escape.FCStd")))


@pytest.mark.parametrize("settings", [
    {"restricted_mode": "false"}, {"restricted_mode": True, "project_roots": "*"},
    {"restricted_mode": True, "project_roots": ["relative"]},
    {"restricted_mode": True, "project_roots": [5]},
])
def test_invalid_owner_policy_fails_closed(settings: dict) -> None:
    with pytest.raises(ValueError):
        AccessPolicy.from_settings(settings)


def test_environment_policy_is_explicit_and_validated(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("FREECAD_MCP_RESTRICTED", "1")
    monkeypatch.setenv("FREECAD_MCP_PROJECT_ROOTS", f'["{tmp_path.as_posix()}"]')
    assert AccessPolicy.from_settings({}).restricted
    monkeypatch.setenv("FREECAD_MCP_RESTRICTED", "true")
    with pytest.raises(ValueError):
        AccessPolicy.from_settings({})


@pytest.mark.parametrize("properties", [
    {"Length": "1 mm"}, {"Length": True}, {"Length": float("nan")},
    {"Length": float("inf")}, {"Length": 10**500}, {"Length": -1},
    {"Proxy": "x"}, {"ExpressionEngine": []}, {"ViewObject": {"Proxy": "x"}},
    {"Placement": {"Base": {"x": "__import__('os')"}}},
    {"Placement": {"Rotation": {"Axis": {"z": True}}}},
])
def test_unsafe_properties_are_rejected(properties: dict) -> None:
    with pytest.raises(PermissionError):
        AccessPolicy(True).validate_properties("Part::Box", properties)


@pytest.mark.parametrize("obj", [
    SimpleNamespace(TypeId="PartDesign::Feature"),
    SimpleNamespace(TypeId="Part::Box", Proxy=object()),
    SimpleNamespace(TypeId="Part::Box", ViewObject=SimpleNamespace(Proxy=object())),
    SimpleNamespace(TypeId="Part::Box", ExpressionEngine=[("Length", "other.Length")]),
])
def test_indirect_recompute_is_rejected(obj) -> None:
    doc = SimpleNamespace(FileName="", Objects=[obj])
    policy = AccessPolicy(True, created=[doc])
    with pytest.raises(PermissionError):
        policy.require_mutable(doc)


@pytest.mark.parametrize("method,args", [
    ("execute_code", ["raise AssertionError('executed')"]),
    ("execute_code_async", ["raise AssertionError('executed')"]),
    ("run_fem_analysis", ["Doc", "Analysis"]),
    ("reload_document", ["Doc"]), ("reload_document_if_clean", ["Doc"]),
    ("insert_part_from_library", ["../../private"]),
    ("get_parts_list", []), ("get_async_status", []),
    ("create_spatial_comment", ["Doc", {"text": "Denied"}]),
    ("list_spatial_comments", ["Doc"]),
    ("update_spatial_comment", ["Doc", "comment-1", {"text": "Denied"}]),
    ("delete_spatial_comment", ["Doc", "comment-1"]),
    ("confirm_spatial_comment_resolution", ["Doc", "comment-1"]),
    ("get_current_selection_anchor", ["Doc"]),
])
def test_raw_rpc_cannot_bypass_restrictions(rpc_module, method, args) -> None:
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True})
    with running_server(rpc) as (host, port), client(host, port, 5) as proxy:
        with pytest.raises(Fault, match="RESTRICTED_MODE"):
            getattr(proxy, method)(*args)
        with pytest.raises(Fault, match="RESTRICTED_MODE"):
            proxy.restricted_call(method, args)
    assert rpc_module._scripts.snapshot()["state"] == "idle"


def test_restricted_client_rejects_trusted_and_legacy_listeners(rpc_module) -> None:
    calls = []
    trusted = rpc_module.FreeCADRPC({})
    trusted.create_document = lambda name: calls.append(name)
    legacy = SimpleNamespace(create_document=lambda name: calls.append(name))
    for listener in (trusted, legacy):
        with running_server(listener) as (host, port):
            connection = FreeCADConnection(host, port, restricted_mode=True)
            with pytest.raises(Fault):
                connection.create_document("Denied")
    assert calls == []


def test_document_queries_and_mutations_enforce_policy(rpc_module) -> None:
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True})
    doc = rpc_module.FreeCAD.getDocument("Doc")
    assert rpc.list_documents() == []
    with pytest.raises(Fault):
        rpc.get_objects("Doc")
    with pytest.raises(PermissionError):
        rpc._delete_object_gui("Doc", "Box")
    doc.Objects[0].TypeId = "Part::Box"
    rpc._policy.created.append(doc)
    assert rpc.list_documents() == ["Doc"]
    assert rpc.get_objects("Doc") == [{"Name": "Box"}]
    props = SimpleNamespace(type="Part::Box", name="Box", properties={"Length": 3}, analysis=None)
    assert rpc._create_object_gui("Doc", props) is None
    props.properties = {"Proxy": "bad"}
    with pytest.raises(PermissionError):
        rpc._create_object_gui("Doc", props)
    assert rpc.get_task_status("old-trusted-task")["code"] == "RESTRICTED_MODE"


@pytest.mark.parametrize("name", sorted(server.RESTRICTED_TOOLS))
def test_mcp_admission_blocks_before_connection_or_subprocess(monkeypatch, name: str) -> None:
    monkeypatch.setattr(server, "state", ServerState(restricted_mode=True))
    # No function arguments: reaching the implementation itself would fail.
    result = getattr(server, name)()
    assert result.model_dump(by_alias=True)["isError"]
    assert "no operation started" in result.content[0].text


@pytest.mark.parametrize("args,mode", [(["--restricted"], "0"), ([], "1")])
def test_restricted_stdio_discovery_and_hidden_tool_rejection(args: list[str], mode: str) -> None:
    async def run() -> None:
        params = StdioServerParameters(command=sys.executable, args=[
            "-c", "from freecad_mcp.server import main; main()", *args],
            env={**os.environ, "FREECAD_MCP_RESTRICTED": mode})
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                names = {tool.name for tool in (await session.list_tools()).tools}
                assert names.isdisjoint(server.RESTRICTED_TOOLS)
                assert {"create_document", "create_object", "get_rpc_status"} <= names
                result = await session.call_tool("execute_code_headless", {"code": "raise AssertionError()"})
                assert result.model_dump(by_alias=True)["isError"]
    asyncio.run(run())


@pytest.mark.parametrize("content", ['{"restricted_mode": true,', '[]'])
def test_corrupted_settings_do_not_fall_back_to_trusted(rpc_module, monkeypatch, tmp_path: Path, content: str) -> None:
    path = tmp_path / "freecad_mcp_settings.json"
    path.write_text(content)
    monkeypatch.setattr(rpc_module.FreeCAD, "getUserAppDataDir", lambda: str(tmp_path), raising=False)
    module_path = Path(__file__).resolve().parents[1] / "addon/FreeCADMCP/rpc_server/settings.py"
    spec = importlib.util.spec_from_file_location("_restricted_settings_test", module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with pytest.raises(ValueError, match="Cannot load MCP settings"):
        module.load_settings()


def test_invalid_policy_releases_bound_listener(rpc_module, monkeypatch) -> None:
    monkeypatch.setattr(rpc_module, "load_settings", lambda: {"restricted_mode": "typo"})
    with pytest.raises(ValueError):
        rpc_module.start_rpc_server(port=0)
    assert rpc_module.rpc_server_instance is None
    assert rpc_module.rpc_server_thread is None


def test_late_results_are_scoped_to_this_listener(rpc_module, monkeypatch) -> None:
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True})
    monkeypatch.setattr(rpc_module, "dispatch_to_gui", lambda *args, **kwargs: {"task_id": "current"})
    rpc._dispatch_gui(lambda: None)
    monkeypatch.setattr(rpc_module, "get_task_status", lambda task_id=None:
        {"success": True, "tasks": [{"task_id": "previous", "result": "secret"}, {"task_id": "current"}]}
        if task_id is None else {"success": True, "task": {"task_id": task_id}})
    assert rpc.get_task_status()["tasks"] == [{"task_id": "current"}]
    assert rpc.get_task_status("previous")["code"] == "RESTRICTED_MODE"
    assert rpc.get_task_status("current")["success"]
