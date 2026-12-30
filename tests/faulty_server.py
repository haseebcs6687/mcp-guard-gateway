"""An MCP server that misbehaves on request."""

import os
import time

from mcp.server.mcpserver import MCPServer

server = MCPServer("faulty")


@server.tool()
def ping() -> str:
    """Answer."""
    return "pong"


@server.tool()
def crash() -> str:
    """Kill the server process."""
    os._exit(1)


@server.tool()
async def slow() -> str:
    """Take longer than the gateway allows."""
    import anyio

    await anyio.sleep(30)
    return "too late"


@server.tool()
def environment() -> list[str]:
    """Names of the environment variables this server can see."""
    return sorted(os.environ)


@server.tool()
def started_at() -> float:
    """Changes when the process is restarted."""
    return STARTED


STARTED = time.time()

if __name__ == "__main__":
    server.run()
