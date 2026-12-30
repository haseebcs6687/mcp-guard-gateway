"""Demo MCP server (stdio): notes kept in memory."""

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

server = MCPServer("notes")
notes = {
    "welcome": "Welcome to the team.",
    "holidays": "The office is closed on 1 January.",
}


@server.tool()
def list_notes() -> list[str]:
    """List the titles of all notes."""
    return sorted(notes)


@server.tool()
def read_note(title: str) -> str:
    """Read one note."""
    if title not in notes:
        raise ToolError(f"no note called {title!r}")
    return notes[title]


@server.tool()
def write_note(title: str, text: str) -> str:
    """Create or replace a note."""
    notes[title] = text
    return f"Saved {title!r}."


@server.tool()
def delete_note(title: str) -> str:
    """Delete a note."""
    if notes.pop(title, None) is None:
        raise ToolError(f"no note called {title!r}")
    return f"Deleted {title!r}."


if __name__ == "__main__":
    server.run()
