"""Command line: serve the gateway, create a key, read the audit log."""

import argparse
import logging
import os
import sys

import uvicorn

from .audit import AuditLog
from .config import ConfigError, load_config
from .gateway import create_app
from .policy import hash_key, new_key


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m mcp_guard", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    serve = commands.add_parser("serve", help="run the gateway")
    serve.add_argument("--config", default="guard.yaml")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8080)

    commands.add_parser("new-key", help="create an API key and its hash")

    audit = commands.add_parser("audit", help="show recent tool calls, newest first")
    audit.add_argument("--db", default="audit.db")
    audit.add_argument("--limit", type=int, default=20)
    audit.add_argument("--agent")
    audit.add_argument("--status")

    args = parser.parse_args(argv)

    if args.command == "new-key":
        key = new_key()
        print(f"API key (give it to the agent, it is not stored):  {key}")
        print(f"key_hash (put it in the config file):              {hash_key(key)}")
        return 0

    if args.command == "audit":
        if not os.path.exists(args.db):
            print(f"error: no audit log at {args.db}", file=sys.stderr)
            return 1
        log = AuditLog(args.db)
        for row in log.recent(args.limit, args.agent, args.status):
            took = "" if row["duration_ms"] is None else f"{row['duration_ms']} ms"
            # repr() keeps control characters chosen by an agent out of the terminal.
            tool = repr(row["tool"])[1:-1]
            arguments = repr(row["arguments"])[1:-1]
            print(f"{row['time']}  {row['agent']:<14} {row['status']:<14} {took:>8}  {tool} {arguments}")
        log.close()
        return 0

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # These log every request with its URL, which may hold a secret.
    for noisy in ("httpx", "httpx2", "mcp"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    try:
        app = create_app(load_config(args.config))
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    uvicorn.run(app, host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
