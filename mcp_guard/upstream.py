"""Connections to the MCP servers behind the gateway."""

import logging
import math
import time
from contextlib import AsyncExitStack

import anyio
import httpx2
import mcp.types as types
from anyio.abc import TaskStatus
from mcp import Client, StdioServerParameters
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import ConnectionClosedError, SessionNotFoundError

from .config import ServerConfig

logger = logging.getLogger("mcp_guard")

CONNECT_TIMEOUT = 20.0
RETRY_DELAYS = (1.0, 2.0, 5.0, 15.0, 30.0)
STABLE_AFTER = 60.0


class UpstreamUnavailable(Exception):
    """There is no working connection. `sent` tells whether the call may have gone out."""

    def __init__(self, sent: bool):
        super().__init__("connection lost during the call" if sent else "not connected")
        self.sent = sent


class Upstream:
    """Keeps one connection open and reconnects when it drops.

    The connection lives in the task running `run`, because the SDK requires
    it to be opened and closed by the same task. Calls come from other tasks.
    """

    def __init__(self, name: str, config: ServerConfig):
        self.name = name
        self.config = config
        # Names from the last successful listing, for the dashboard.
        self.known_tools: list[str] = []
        self._client: Client | None = None
        self._lost = anyio.Event()

    @property
    def connected(self) -> bool:
        return self._client is not None

    async def _open(self, stack: AsyncExitStack) -> Client:
        if self.config.command is not None:
            # The SDK passes only a short list of basic variables (PATH and the
            # like) plus `env`, so the gateway's own secrets are not inherited.
            target = StdioServerParameters(
                command=self.config.command,
                args=self.config.args,
                env=self.config.env or None,
                cwd=self.config.cwd,
            )
        else:
            http = await stack.enter_async_context(
                httpx2.AsyncClient(headers=self.config.headers, timeout=self.config.timeout_seconds)
            )
            target = streamable_http_client(
                self.config.url, http_client=http, keep_open_on_network_error=True
            )
        # Results are passed on as they are, so the agent's client validates them.
        return await stack.enter_async_context(Client(target, cache=None, validate_tool_results=False))

    async def run(self, *, task_status: TaskStatus[None] = anyio.TASK_STATUS_IGNORED) -> None:
        """Stay connected until cancelled. Reports started after the first attempt."""
        failures = 0
        reported = False
        while True:
            self._lost = anyio.Event()
            connected_at = None
            try:
                # The time limit surrounds the whole connection, because scopes must
                # close in reverse order. It is lifted once the connection is open.
                with anyio.fail_after(CONNECT_TIMEOUT) as limit:
                    async with AsyncExitStack() as stack:
                        client = await self._open(stack)
                        limit.deadline = math.inf
                        self._client = client
                        connected_at = time.monotonic()
                        logger.info("connected to server %s", self.name)
                        if not reported:
                            reported = True
                            task_status.started()
                        await self._lost.wait()
                        self._client = None
            except Exception as exc:  # any failure of one server must not stop the others
                # Only the type is logged: the message can contain a URL or a header.
                logger.warning("server %s: %s", self.name, type(exc).__name__)
            finally:
                self._client = None
            if not reported:
                reported = True
                task_status.started()
            if connected_at and time.monotonic() - connected_at > STABLE_AFTER:
                failures = 0
            delay = RETRY_DELAYS[min(failures, len(RETRY_DELAYS) - 1)]
            failures += 1
            logger.warning("server %s is down, retrying in %.0f s", self.name, delay)
            await anyio.sleep(delay)

    async def list_tools(self) -> list[types.Tool]:
        client, lost = self._current()
        tools: list[types.Tool] = []
        cursor = None
        try:
            with anyio.fail_after(self.config.timeout_seconds):
                while True:
                    page = await client.list_tools(cursor=cursor)
                    tools.extend(page.tools)
                    cursor = page.next_cursor
                    if not cursor:
                        self.known_tools = [tool.name for tool in tools]
                        return tools
        except (ConnectionClosedError, SessionNotFoundError) as exc:
            lost.set()
            raise UpstreamUnavailable(sent=True) from exc

    async def call_tool(self, tool: str, arguments: dict) -> types.CallToolResult:
        """Forward one call. It is never repeated: the first try may have had an effect."""
        client, lost = self._current()
        try:
            with anyio.fail_after(self.config.timeout_seconds):
                return await client.call_tool(tool, arguments)
        except (ConnectionClosedError, SessionNotFoundError) as exc:
            lost.set()
            raise UpstreamUnavailable(sent=True) from exc

    def _current(self) -> tuple[Client, anyio.Event]:
        # The event belongs to this connection, so a late failure on an old
        # connection cannot drop the new one.
        if self._client is None:
            raise UpstreamUnavailable(sent=False)
        return self._client, self._lost
