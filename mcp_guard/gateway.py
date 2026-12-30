"""The gateway: an MCP server that checks each call, then forwards it."""

import logging
import math
import sqlite3
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import anyio
import mcp.types as types
from anyio.to_thread import run_sync
from mcp.server.lowlevel import Server
from mcp.server.transport_security import TransportSecuritySettings
from mcp.shared.exceptions import MCPError
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route
from starlette.types import ASGIApp, Receive, Scope, Send

from .audit import AuditLog
from .config import GatewayConfig
from .dashboard import dashboard_routes
from .policy import TokenBucket, hash_key, is_allowed
from .redact import redact, redacted_json
from .upstream import Upstream, UpstreamUnavailable

logger = logging.getLogger("mcp_guard")

SEPARATOR = "__"
MAX_TOOL_NAME = 200


def _error(text: str) -> types.CallToolResult:
    return types.CallToolResult(content=[types.TextContent(type="text", text=text)], is_error=True)


class Gateway:
    def __init__(self, config: GatewayConfig, audit: AuditLog):
        self.config = config
        self.audit = audit
        self.upstreams = {name: Upstream(name, server) for name, server in config.servers.items()}
        self.buckets = {name: TokenBucket(agent.rate_limit) for name, agent in config.agents.items()}
        self.agent_by_hash = {agent.key_hash: name for name, agent in config.agents.items()}

    def authenticate(self, authorization: str) -> str | None:
        scheme, _, key = authorization.partition(" ")
        if scheme.lower() != "bearer" or not key:
            return None
        return self.agent_by_hash.get(hash_key(key.strip()))

    async def list_tools(self, agent: str) -> list[types.Tool]:
        """The tools this agent may call. Servers that are down are left out."""
        found: dict[str, list[types.Tool]] = {}

        async def fetch(upstream: Upstream) -> None:
            try:
                found[upstream.name] = await upstream.list_tools()
            except (UpstreamUnavailable, MCPError, TimeoutError) as exc:
                logger.warning("no tools from server %s: %s", upstream.name, type(exc).__name__)

        async with anyio.create_task_group() as group:
            for upstream in self.upstreams.values():
                group.start_soon(fetch, upstream)

        policy = self.config.agents[agent]
        return [
            tool.model_copy(update={"name": full_name})
            for server in self.upstreams
            for tool in found.get(server, [])
            if is_allowed(policy, full_name := f"{server}{SEPARATOR}{tool.name}")
        ]

    async def call_tool(self, agent: str, tool: str, arguments: dict) -> types.CallToolResult:
        # The tool name comes from the agent, so it is cleaned like any argument.
        logged_name = redact(tool[:MAX_TOOL_NAME])

        async def record(status: str) -> int | None:
            try:
                return await run_sync(self.audit.write, agent, logged_name, redacted_json(arguments), status)
            except sqlite3.Error:
                logger.exception("cannot write to the audit log")
                return None

        # Refused calls count too, so an agent cannot probe for tools without limit.
        wait = self.buckets[agent].take()
        if wait:
            await record("rate_limited")
            return _error(f"Rate limit reached. Try again in {math.ceil(wait)} s.")

        server, _, name = tool.partition(SEPARATOR)
        upstream = self.upstreams.get(server)
        if upstream is None or not is_allowed(self.config.agents[agent], tool):
            await record("denied")
            # The same answer for a missing and a forbidden tool, so neither is revealed.
            return _error("This tool is not available to you.")

        row_id = await record("started")
        if row_id is None:
            return _error("The gateway cannot write its audit log, so the call was not made.")

        status = "cancelled"
        started = time.monotonic()
        try:
            result = await upstream.call_tool(name, arguments)
            status = "tool_error" if result.is_error else "ok"
            return result
        except TimeoutError:
            status = "timeout"
            return _error("The server did not answer in time. The action may still have happened.")
        except UpstreamUnavailable as exc:
            status = "unavailable"
            if exc.sent:
                return _error("The connection was lost. The action may still have happened.")
            return _error("The server is not available right now. The call was not made.")
        except MCPError as exc:
            status = "upstream_error"
            return _error(f"The server rejected the call: {exc.error.message}")
        except Exception:
            status = "gateway_error"
            logger.exception("call to server %s failed", server)
            return _error("The gateway could not complete the call.")
        finally:
            duration = round((time.monotonic() - started) * 1000)
            # Shielded, so a call the agent gave up on is still completed in the log.
            with anyio.CancelScope(shield=True):
                try:
                    await run_sync(self.audit.finish, row_id, status, duration)
                except sqlite3.Error:
                    logger.exception("cannot complete audit row %s", row_id)

    @asynccontextmanager
    async def running(self) -> AsyncIterator[None]:
        """Connect to every server, and warn about agents that end up with no tools."""
        async with anyio.create_task_group() as group:
            async with anyio.create_task_group() as starting:
                for upstream in self.upstreams.values():
                    starting.start_soon(group.start, upstream.run)
            for name in self.config.agents:
                if not await self.list_tools(name):
                    logger.warning("agent %s has no usable tools right now", name)
            yield
            group.cancel_scope.cancel()


class RequireKey:
    """ASGI middleware: 401 without a valid key, else store the agent name."""

    def __init__(self, app: ASGIApp, gateway: Gateway):
        self.app = app
        self.gateway = gateway

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            request = Request(scope)
            agent = self.gateway.authenticate(request.headers.get("authorization", ""))
            if agent is None:
                logger.warning("rejected a request without a valid key")
                response = JSONResponse(
                    {"error": "missing or invalid API key"},
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer"},
                )
                await response(scope, receive, send)
                return
            request.state.agent = agent
        await self.app(scope, receive, send)


def build_mcp_server(gateway: Gateway) -> Server:
    # The agent is read from each request and never kept in a session, so a
    # session id is of no use to anyone else.
    async def on_list_tools(ctx, _params) -> types.ListToolsResult:
        return types.ListToolsResult(tools=await gateway.list_tools(ctx.request.state.agent))

    async def on_call_tool(ctx, params: types.CallToolRequestParams) -> types.CallToolResult:
        return await gateway.call_tool(ctx.request.state.agent, params.name, params.arguments or {})

    return Server("mcp-guard-gateway", on_list_tools=on_list_tools, on_call_tool=on_call_tool)


def create_app(config: GatewayConfig) -> Starlette:
    audit = AuditLog(config.audit_db)
    gateway = Gateway(config, audit)
    mcp_app = build_mcp_server(gateway).streamable_http_app(
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(allowed_hosts=config.allowed_hosts),
    )

    async def health(_request: Request) -> JSONResponse:
        up = sum(upstream.connected for upstream in gateway.upstreams.values())
        total = len(gateway.upstreams)
        return JSONResponse(
            {"status": "ok" if up == total else "degraded", "servers_up": up, "servers": total}
        )

    @asynccontextmanager
    async def lifespan(_app: Starlette) -> AsyncIterator[None]:
        try:
            async with gateway.running(), mcp_app.router.lifespan_context(mcp_app):
                yield
        finally:
            audit.close()

    app = Starlette(
        routes=[
            Route("/healthz", health),
            *(dashboard_routes(gateway) if config.admin_key_hash else []),
            Mount("/", app=RequireKey(mcp_app, gateway)),
        ],
        lifespan=lifespan,
    )
    app.state.gateway = gateway
    return app
