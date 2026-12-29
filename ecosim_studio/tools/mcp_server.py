"""MCP server of one project: a thin layer over ``tools``.

    ecosimstudio mcp <project>

It talks to Claude through standard input and output.
"""
import json
import sys

import anyio
import anyio.to_thread
import mcp_types as types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from .. import __version__
from . import TOOLS, Toolbox, call


def build(root):
    box = Toolbox(root)
    listed = [types.Tool(name=name, description=getattr(Toolbox, name).__doc__.strip(),
                         input_schema=schema) for name, schema in TOOLS.items()]

    async def list_tools(context, params):
        return types.ListToolsResult(tools=listed)

    async def call_tool(context, params):
        result = await anyio.to_thread.run_sync(call, box, params.name, params.arguments or {})
        return types.CallToolResult(
            content=[types.TextContent(type='text', text=json.dumps(result, ensure_ascii=False))],
            is_error='error' in result)
    return Server('ecosimstudio', version=__version__, on_list_tools=list_tools,
                  on_call_tool=call_tool)


async def _serve(server):
    async with stdio_server() as (read, write):
        sys.stdout = sys.stderr  # a stray print must not disturb the protocol
        await server.run(read, write, server.create_initialization_options())


def main(root):
    anyio.run(_serve, build(root))
    return 0
