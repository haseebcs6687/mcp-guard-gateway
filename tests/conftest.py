import asyncio
import socket
import sys
import threading
import time
from pathlib import Path

import httpx2
import pytest
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from mcp_guard.config import GatewayConfig
from mcp_guard.gateway import create_app
from mcp_guard.policy import hash_key, new_key

ROOT = Path(__file__).parent.parent


def stdio(path: str, **extra) -> dict:
    return {"command": sys.executable, "args": [str(ROOT / path)], **extra}


class RunningGateway:
    """The real app on a real port, with real child processes behind it."""

    def __init__(self, servers: dict, agents: dict, audit_db: str, **options):
        self.keys = {name: new_key() for name in agents}
        config = GatewayConfig(
            servers=servers,
            agents={name: {"key_hash": hash_key(self.keys[name]), **agent} for name, agent in agents.items()},
            audit_db=audit_db,
            **options,
        )
        self.app = create_app(config)
        self.gateway = self.app.state.gateway
        self.socket = socket.create_server(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self.socket.getsockname()[1]}"
        self.server = uvicorn.Server(uvicorn.Config(self.app, log_level="warning"))
        self.thread = threading.Thread(target=self.server.run, kwargs={"sockets": [self.socket]})

    def __enter__(self):
        self.thread.start()
        deadline = time.monotonic() + 40
        while not self.server.started:
            if not self.thread.is_alive() or time.monotonic() > deadline:
                raise RuntimeError("the gateway did not start")
            time.sleep(0.05)
        return self

    def __exit__(self, *_):
        self.server.should_exit = True
        self.thread.join(20)
        assert not self.thread.is_alive(), "the gateway did not stop"

    def run(self, agent: str, action):
        """Connect as `agent` with the official MCP client and run `action(client)`."""

        async def main():
            headers = {"Authorization": f"Bearer {self.keys[agent]}"}
            async with httpx2.AsyncClient(headers=headers, timeout=30) as http:
                async with Client(streamable_http_client(f"{self.url}/mcp", http_client=http)) as client:
                    return await action(client)

        return asyncio.run(main())

    def tools(self, agent: str) -> list[str]:
        async def action(client):
            return [tool.name for tool in (await client.list_tools()).tools]

        return self.run(agent, action)

    def call(self, agent: str, tool: str, arguments: dict | None = None):
        return self.run(agent, lambda client: client.call_tool(tool, arguments or {}))

    def last(self, agent: str) -> dict:
        return self.gateway.audit.recent(1, agent)[0]


@pytest.fixture(scope="session")
def guard(tmp_path_factory):
    """Shared by tests that leave the servers healthy."""
    servers = {"notes": stdio("demo_servers/notes.py"), "tickets": stdio("demo_servers/tickets.py")}
    agents = {
        "reader": {"allow": ["notes__list_notes", "notes__read_note"]},
        "support": {"allow": ["tickets__*", "notes__*"], "deny": ["*__refund", "notes__delete_*"]},
        "nobody": {},
        "hurried": {"allow": ["notes__*"], "rate_limit": {"per_minute": 1, "burst": 2}},
    }
    with RunningGateway(servers, agents, str(tmp_path_factory.mktemp("audit") / "audit.db")) as running:
        yield running


@pytest.fixture
def faulty(tmp_path):
    servers = {
        "faulty": stdio("tests/faulty_server.py", timeout_seconds=3, env={"GIVEN": "yes"}),
        "notes": stdio("demo_servers/notes.py"),
    }
    agents = {"tester": {"allow": ["*"]}}
    with RunningGateway(servers, agents, str(tmp_path / "audit.db")) as running:
        yield running
