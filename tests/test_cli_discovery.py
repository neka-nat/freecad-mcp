"""The installed console script must support discovery without a running FreeCAD GUI."""

import asyncio
import shutil
import sysconfig

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def test_cli_discovers_document_tools_without_freecad() -> None:
    # Use the entry point from this SDK matrix environment, even if another
    # freecad-mcp is installed elsewhere on PATH.
    command = shutil.which("freecad-mcp", path=sysconfig.get_path("scripts"))
    assert command is not None, "Missing freecad-mcp console script in the test environment"
    params = StdioServerParameters(command=command, args=[], env={"FREECAD_MCP_RESTRICTED": "0"})

    async def discover() -> set[str]:
        with anyio.fail_after(30):
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    await session.send_ping()
                    return {tool.name for tool in (await session.list_tools()).tools}

    names = asyncio.run(discover())
    assert {"list_documents", "get_rpc_status", "execute_code_headless"} <= names
