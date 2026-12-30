"""Start the gateway with two demo servers and show what each agent can do.

    python examples/demo.py
    python examples/demo.py --dashboard    keep running, with sample traffic and the dashboard

Needs no API key and no account. Keys, config and audit log live in a temporary folder.
"""

import asyncio
import os
import random
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx2
import yaml
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mcp_guard.audit import AuditLog  # noqa: E402
from mcp_guard.policy import hash_key, new_key  # noqa: E402

PORT = 8089
URL = f"http://127.0.0.1:{PORT}"
CALLS = [
    ("reader", "notes__read_note", {"title": "welcome"}),
    ("reader", "notes__delete_note", {"title": "welcome"}),
    ("support", "tickets__close_ticket", {"ticket_id": 101}),
    ("support", "tickets__refund", {"ticket_id": 101, "amount": 500}),
    ("support", "notes__write_note", {"title": "db", "text": "postgres://admin:hunter2@db/app"}),
    ("support", "notes__list_notes", {}),
    ("support", "notes__list_notes", {}),
]


async def show(keys: dict[str, str]) -> None:
    for agent, key in keys.items():
        headers = {"Authorization": f"Bearer {key}"}
        async with httpx2.AsyncClient(headers=headers) as http:
            async with Client(streamable_http_client(f"{URL}/mcp", http_client=http)) as client:
                tools = [tool.name for tool in (await client.list_tools()).tools]
                print(f"\n{agent} sees: {', '.join(tools)}")
                for name, tool, arguments in CALLS:
                    if name == agent:
                        result = await client.call_tool(tool, arguments)
                        mark = "refused/failed" if result.is_error else "ok"
                        print(f"  {tool:<24} {mark:<15} {' | '.join(c.text for c in result.content)}")


# Sample traffic for the dashboard: what each agent keeps trying.
TRAFFIC = {
    "reader": [
        ("notes__list_notes", {}),
        ("notes__read_note", {"title": "welcome"}),
        ("notes__read_note", {"title": "holidays"}),
        ("notes__read_note", {"title": "welcome"}),
        ("notes__delete_note", {"title": "welcome"}),
    ],
    "support": [
        ("tickets__list_tickets", {}),
        ("tickets__close_ticket", {"ticket_id": 101}),
        ("tickets__list_tickets", {}),
        ("notes__write_note", {"title": "db", "text": "postgres://admin:hunter2@db/app"}),
        ("tickets__refund", {"ticket_id": 102, "amount": 500}),
    ],
    "reports": [
        ("tickets__list_tickets", {}),
        ("tickets__list_tickets", {}),
        ("tickets__list_tickets", {}),
        ("notes__write_note", {"title": "weekly", "text": "All quiet."}),
    ],
}


async def traffic(agent: str, key: str) -> None:
    choose = random.Random(agent)  # noqa: S311
    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {key}"}) as http:
        async with Client(streamable_http_client(f"{URL}/mcp", http_client=http)) as client:
            while True:
                tool, arguments = choose.choice(TRAFFIC[agent])
                await client.call_tool(tool, arguments)
                await asyncio.sleep(choose.uniform(2, 7))


async def keep_running(keys: dict[str, str]) -> None:
    await asyncio.gather(*(traffic(agent, key) for agent, key in keys.items()))


def wait_until_ready(process: subprocess.Popen) -> None:
    for _ in range(300):
        if process.poll() is not None:
            sys.exit("The gateway stopped while starting.")
        try:
            httpx2.get(f"{URL}/healthz")
            return
        except httpx2.TransportError:
            time.sleep(0.1)
    sys.exit("The gateway did not start in time.")


def main() -> None:
    keys = {"reader": new_key(), "support": new_key()}
    policies = {
        "reader": {"allow": ["notes__list_notes", "notes__read_note"]},
        "support": {
            "allow": ["tickets__*", "notes__*"],
            "deny": ["tickets__refund", "notes__delete_*"],
            "rate_limit": {"per_minute": 4, "burst": 4},
        },
    }
    dashboard = "--dashboard" in sys.argv[1:]
    admin_key = new_key()
    if dashboard:
        keys["reports"] = new_key()
        policies["reports"] = {
            "allow": ["tickets__list_tickets"],
            "rate_limit": {"per_minute": 12, "burst": 3},
        }
        policies["support"]["rate_limit"] = {"per_minute": 15, "burst": 4}
    with tempfile.TemporaryDirectory() as folder:
        database = str(Path(folder) / "audit.db")
        config = {
            "audit_db": database,
            "servers": {
                name: {"command": sys.executable, "args": [str(ROOT / "demo_servers" / f"{name}.py")]}
                for name in ("notes", "tickets")
            },
            "agents": {name: {"key_hash": hash_key(keys[name]), **policies[name]} for name in keys},
        }
        if dashboard:
            config["admin_key_hash"] = hash_key(admin_key)
        path = Path(folder) / "guard.yaml"
        path.write_text(yaml.safe_dump(config), encoding="utf-8")
        gateway = subprocess.Popen(  # noqa: S603
            [sys.executable, "-m", "mcp_guard", "serve", "--config", str(path), "--port", str(PORT)],
            cwd=ROOT,
            env=os.environ,
            stderr=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
        )
        try:
            wait_until_ready(gateway)
            if dashboard:
                print(f"Dashboard:  {URL}/dashboard\nAdmin key:  {admin_key}\nStop with Ctrl+C.", flush=True)
                asyncio.run(keep_running(keys))
            asyncio.run(show(keys))
        except KeyboardInterrupt:
            return
        finally:
            gateway.terminate()
            gateway.wait(15)

        print("\nAudit log:")
        log = AuditLog(database)
        for row in reversed(log.recent()):
            print(f"  {row['agent']:<8} {row['status']:<13} {row['tool']:<24} {row['arguments']}")
        log.close()


if __name__ == "__main__":
    main()
