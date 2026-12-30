"""A server reached by URL: headers, no key passthrough, and recovery."""

import socket
import threading
import time

import pytest
import uvicorn
from conftest import RunningGateway
from mcp.server.mcpserver import Context, MCPServer


class HttpServer:
    """A real MCP server over HTTP that reports the Authorization header it received."""

    def __init__(self, port: int = 0):
        server = MCPServer("remote")

        @server.tool()
        def whoami(ctx: Context) -> str:
            """The Authorization header of this request."""
            return ctx.request_context.request.headers.get("authorization", "none")

        self.socket = socket.create_server(("127.0.0.1", port))
        self.port = self.socket.getsockname()[1]
        config = uvicorn.Config(server.streamable_http_app(), log_level="warning")
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, kwargs={"sockets": [self.socket]})
        self.thread.start()
        while not self.server.started:
            time.sleep(0.05)

    def stop(self):
        self.server.should_exit = True
        self.thread.join(10)
        self.socket.close()


@pytest.fixture
def remote(tmp_path):
    upstream = HttpServer()
    config = {
        "url": f"http://127.0.0.1:{upstream.port}/mcp",
        "headers": {"Authorization": "Bearer upstream-token"},
        "timeout_seconds": 5,
    }
    agents = {"tester": {"allow": ["remote__*"]}}
    try:
        with RunningGateway({"remote": config}, agents, str(tmp_path / "audit.db")) as running:
            running.upstream = upstream
            yield running
    finally:
        running.upstream.stop()


def test_the_server_gets_its_own_token_and_never_the_agent_key(remote):
    assert remote.call("tester", "remote__whoami").content[0].text == "Bearer upstream-token"


def test_the_gateway_recovers_after_the_server_was_away(remote):
    port = remote.upstream.port
    remote.upstream.stop()
    assert remote.call("tester", "remote__whoami").is_error
    assert remote.last("tester")["status"] == "unavailable"
    remote.upstream = HttpServer(port)
    deadline = time.monotonic() + 20
    while remote.call("tester", "remote__whoami").is_error:
        assert time.monotonic() < deadline, "the gateway did not reconnect"
        time.sleep(0.3)
