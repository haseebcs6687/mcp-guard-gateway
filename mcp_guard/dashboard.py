"""A read-only dashboard: servers, what each agent may use, and the audit log.

It exists only when `admin_key_hash` is set. The page itself holds no data; it
asks for the admin key and sends it with each request. That key cannot call tools.
"""

from __future__ import annotations

import secrets
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from anyio.to_thread import run_sync
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from .policy import hash_key, is_allowed

if TYPE_CHECKING:
    from .gateway import Gateway

STATIC = Path(__file__).parent / "static"
FILES = {
    "": ("dashboard.html", "text/html"),
    "dashboard.css": ("dashboard.css", "text/css"),
    "dashboard.js": ("dashboard.js", "text/javascript"),
}
PAGE_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-cache",
}
WINDOW = timedelta(hours=24)
MAX_ROWS = 200


def describe(gateway: Gateway) -> dict[str, Any]:
    """Servers and policies. Never keys, hashes, commands, URLs or headers."""
    tools = [f"{name}__{tool}" for name, up in gateway.upstreams.items() for tool in up.known_tools]
    return {
        "servers": [
            {"name": name, "connected": up.connected, "tools": len(up.known_tools)}
            for name, up in gateway.upstreams.items()
        ],
        "tools": tools,
        "agents": [
            {
                "name": name,
                "allowed": [tool for tool in tools if is_allowed(policy, tool)],
                "per_minute": policy.rate_limit.per_minute,
                "burst": int(gateway.buckets[name].capacity),
                "available": int(gateway.buckets[name].available()),
            }
            for name, policy in gateway.config.agents.items()
        ],
    }


def dashboard_routes(gateway: Gateway) -> list[Route]:
    async def page(request: Request) -> Response:
        name, media_type = FILES.get(request.path_params.get("file", ""), (None, None))
        if name is None:
            return Response(status_code=404)
        content = await run_sync((STATIC / name).read_bytes)
        return Response(content, media_type=media_type, headers=PAGE_HEADERS)

    async def data(request: Request) -> Response:
        scheme, _, key = request.headers.get("authorization", "").partition(" ")
        expected = gateway.config.admin_key_hash or ""
        if scheme.lower() != "bearer" or not secrets.compare_digest(hash_key(key.strip()), expected):
            return JSONResponse({"error": "missing or invalid admin key"}, status_code=401)
        agent = request.query_params.get("agent") or None
        status = request.query_params.get("status") or None
        since = (datetime.now(UTC) - WINDOW).isoformat(timespec="milliseconds")
        try:
            calls = await run_sync(gateway.audit.recent, MAX_ROWS, agent, status)
            counts = await run_sync(gateway.audit.counts, since)
        except sqlite3.Error:
            return JSONResponse({"error": "the audit log cannot be read"}, status_code=503)
        return JSONResponse(
            {**describe(gateway), "counts": counts, "calls": calls}, headers={"Cache-Control": "no-store"}
        )

    return [
        Route("/dashboard", page),
        Route("/dashboard/data", data),
        Route("/dashboard/{file}", page),
    ]
