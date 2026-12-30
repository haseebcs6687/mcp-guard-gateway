"""Demo MCP server (stdio): support tickets with a refund tool, kept in memory."""

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

server = MCPServer("tickets")
tickets = {
    101: {"subject": "Charged twice", "status": "open"},
    102: {"subject": "Cannot sign in", "status": "open"},
}


@server.tool()
def list_tickets() -> list[dict]:
    """List all support tickets."""
    return [{"id": number, **ticket} for number, ticket in tickets.items()]


@server.tool()
def close_ticket(ticket_id: int) -> str:
    """Close a ticket."""
    if ticket_id not in tickets:
        raise ToolError(f"no ticket {ticket_id}")
    tickets[ticket_id]["status"] = "closed"
    return f"Ticket {ticket_id} is closed."


@server.tool()
def refund(ticket_id: int, amount: float) -> str:
    """Refund a customer (demo only, no real money)."""
    if ticket_id not in tickets:
        raise ToolError(f"no ticket {ticket_id}")
    return f"Refunded {amount:.2f} for ticket {ticket_id}."


if __name__ == "__main__":
    server.run()
