"""Measure what the gateway adds to a call: the same tool, direct and through the gateway.

python examples/overhead.py
"""

import asyncio
import statistics
import sys
import tempfile
import time
from pathlib import Path

import httpx2
import uvicorn
from mcp import Client, StdioServerParameters
from mcp.client.streamable_http import streamable_http_client

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mcp_guard.config import GatewayConfig  # noqa: E402
from mcp_guard.gateway import create_app  # noqa: E402
from mcp_guard.policy import hash_key, new_key  # noqa: E402

CALLS = 500
PORT = 8090
SERVER = {"command": sys.executable, "args": [str(ROOT / "demo_servers" / "notes.py")]}


async def measure(label: str, client: Client, tool: str) -> None:
    times = []
    for number in range(CALLS + 20):
        start = time.perf_counter()
        result = await client.call_tool(tool, {"title": "welcome"})
        if result.is_error:
            sys.exit(f"call failed: {result.content[0].text}")
        if number >= 20:  # the first calls only warm things up
            times.append((time.perf_counter() - start) * 1000)
    p95 = statistics.quantiles(times, n=20)[-1]
    print(f"{label:<20} median {statistics.median(times):.1f} ms   p95 {p95:.1f} ms   ({CALLS} calls)")


async def main() -> None:
    async with Client(StdioServerParameters(**SERVER), validate_tool_results=False) as client:
        await measure("direct (stdio)", client, "read_note")

    key = new_key()
    with tempfile.TemporaryDirectory() as folder:
        agent = {"key_hash": hash_key(key), "allow": ["notes__*"], "rate_limit": {"per_minute": 100_000}}
        config = GatewayConfig(
            servers={"notes": SERVER}, agents={"bench": agent}, audit_db=str(Path(folder) / "audit.db")
        )
        server = uvicorn.Server(uvicorn.Config(create_app(config), port=PORT, log_level="warning"))
        task = asyncio.create_task(server.serve())
        while not server.started:  # noqa: ASYNC110
            await asyncio.sleep(0.05)
        async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {key}"}) as http:
            url = f"http://127.0.0.1:{PORT}/mcp"
            transport = streamable_http_client(url, http_client=http)
            async with Client(transport, validate_tool_results=False) as client:
                await measure("through the gateway", client, "notes__read_note")
        server.should_exit = True
        await task


if __name__ == "__main__":
    asyncio.run(main())
