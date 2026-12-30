# MCP Guard Gateway

[![CI](https://github.com/haseebcs6687/mcp-guard-gateway/actions/workflows/ci.yml/badge.svg)](https://github.com/haseebcs6687/mcp-guard-gateway/actions/workflows/ci.yml)

A security gateway between AI agents and [MCP](https://modelcontextprotocol.io) servers. An agent that connects to an MCP server directly can call every tool on it. Behind this gateway, each agent has its own key, sees only the tools it was given, is limited in how often it can call them, and leaves a record of every call.

```mermaid
flowchart LR
    A[Agent] -- "MCP over HTTP<br/>Bearer key" --> G
    subgraph G[Gateway]
        direction LR
        K[API key] --> R[Rate limit] --> P[Tool allow-list] --> L[Audit log]
    end
    G -- stdio --> N[MCP server]
    G -- "HTTP, own token" --> T[MCP server]
```

## Features

- **API keys:** one per agent. The config file holds only the SHA-256 hash.
- **Tool allow-lists:** nothing is allowed by default, and `deny` wins over `allow`. Forbidden tools are left out of the list and refused when called by name.
- **Rate limits:** a token bucket per agent. Refused calls count too.
- **Audit log:** each call is written to SQLite before it is forwarded. If the log cannot be written, the call is not made. Secrets in arguments are masked.
- **Isolation:** an agent's key is never passed to a server. A stdio server gets only its own variables, not the gateway's environment.
- **Dashboard (optional):** a read-only page with the servers, which agent may use which tool, and the audit log. Off unless you set a separate admin key.
- **Recovery:** a server that crashes or disappears is reconnected while the others keep working. A call is never repeated automatically, because the first try may have had an effect.

**Stack:** Python, the official MCP SDK v2, Starlette, SQLite, Docker.

## Try it

Needs Python 3.11 or later. No account or API key.

```bash
python -m venv .venv
.venv\Scripts\activate          # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
python examples/demo.py
```

The demo starts the gateway with two small servers (notes and support tickets) and connects as two agents. Its output:

```text
reader sees: notes__list_notes, notes__read_note
  notes__read_note         ok              Welcome to the team.
  notes__delete_note       refused/failed  This tool is not available to you.

support sees: notes__list_notes, notes__read_note, notes__write_note, tickets__list_tickets, tickets__close_ticket
  tickets__close_ticket    ok              Ticket 101 is closed.
  tickets__refund          refused/failed  This tool is not available to you.
  notes__write_note        ok              Saved 'db'.
  notes__list_notes        ok              db | holidays | welcome
  notes__list_notes        refused/failed  Rate limit reached. Try again in 15 s.

Audit log:
  reader   ok            notes__read_note         {"title": "welcome"}
  reader   denied        notes__delete_note       {"title": "welcome"}
  support  ok            tickets__close_ticket    {"ticket_id": 101}
  support  denied        tickets__refund          {"ticket_id": 101, "amount": 500}
  support  ok            notes__write_note        {"title": "db", "text": "postgres://[redacted]@db/app"}
  support  ok            notes__list_notes        {}
  support  rate_limited  notes__list_notes        {}
```

## Dashboard

![Dashboard with server status, tool access per agent and the audit log](docs/dashboard.png)

To see it with sample traffic:

```bash
python examples/demo.py --dashboard
```

It prints the address and an admin key. On your own gateway, create a key with `python -m mcp_guard new-key`, put the hash in `guard.yaml` as `admin_key_hash`, and open `http://127.0.0.1:8080/dashboard`.

- The admin key only reads. It cannot call tools, and an agent's key cannot open the dashboard.
- Without `admin_key_hash` the dashboard does not exist.
- It shows no keys, hashes, server commands, URLs or headers. Arguments are shown masked, as they are stored.
- Policies are edited in `guard.yaml`, not here.

## Set it up

1. Copy `guard.example.yaml` to `guard.yaml` and list your servers and agents.
2. Run `python -m mcp_guard new-key` for each agent. Give the key to the agent and put the hash in `guard.yaml`.
3. Start the gateway:

   ```bash
   python -m mcp_guard serve --config guard.yaml
   ```

4. Point the MCP client at `http://127.0.0.1:8080/mcp` with the header `Authorization: Bearer <key>`.

Write secrets for upstream servers as `${NAME}` in the file; they are read from the environment.

| Command or URL | Purpose |
|---|---|
| `python -m mcp_guard audit --agent support-bot --status denied` | Recent calls, newest first |
| `GET /healthz` | How many servers are connected (no key needed, no names shown) |
| `docker compose up --build` | Run in a container on `127.0.0.1:8080` |

The audit status is one of `ok`, `tool_error`, `denied`, `rate_limited`, `timeout`, `unavailable`, `upstream_error`, `gateway_error`, `cancelled` or `started` (the gateway stopped during the call).

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

There are 70 tests. The gateway tests are end to end: the official MCP client talks over HTTP to the running gateway, which talks to real server processes. They cover a server that crashes, one that hangs, and one that goes away and returns. CI runs them on Linux and Windows, and builds and starts the Docker image.

## What it costs

`python examples/overhead.py` calls the same tool 500 times, directly and through the gateway. On a Windows 11 laptop:

| Path | Median | p95 |
|---|---|---|
| Direct (stdio) | 2.4 ms | 3.9 ms |
| Through the gateway | 13.9 ms | 22.1 ms |

The difference includes the extra HTTP hop and two audit log writes. The calls were made one at a time; throughput under load was not measured.

## Limitations

- **Tools only.** MCP resources, prompts, and requests from a server back to the agent (sampling, elicitation) are not forwarded.
- **One process.** Rate limits are kept in memory, so they reset on restart and are not shared between instances.
- **Static config.** Adding or revoking a key needs a restart.
- **Allow-lists are per tool, not per argument.** The gateway cannot allow small refunds and block large ones.
- **Tool descriptions and results are passed on unchecked.** It does not detect prompt injection in them.
- **Masking is best effort.** It recognises common key formats and names such as `password`. A secret written as ordinary text will be logged.
- **The audit log is not tamper-proof.** Anyone who can write to the database file can change it. Requests with an invalid key appear only in the server log.
- **One admin key.** The dashboard has no user accounts. It shows the 200 most recent calls that match the filters.
- **No TLS.** Put it behind a reverse proxy before exposing it to a network.
