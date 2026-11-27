from __future__ import annotations

from mcp.server.mcpserver import MCPServer
from starlette.responses import JSONResponse
from starlette.routing import Route
import uvicorn

from .config import Config
from .service import KnowledgeService


def create_server(service: KnowledgeService) -> MCPServer:
    server = MCPServer(
        "obsidian-mysql-mcp",
        version="0.1.0",
        instructions=(
            "Search and read an Obsidian vault indexed in MySQL. "
            "Use obsidian_append to write only into inbox/."
        ),
    )

    @server.custom_route("/health", methods=["GET"])
    async def _health(_request):
        return JSONResponse({"ok": True, "mcp_path": "/mcp"})

    @server.tool()
    def obsidian_search(query: str, limit: int = 10) -> list[dict]:
        """Search indexed Obsidian notes by title, path or body text."""
        return service.search(query, limit)

    @server.tool()
    def obsidian_read(path: str, max_chars: int = 20000) -> dict:
        """Read one indexed note by its vault-relative Markdown path."""
        return service.read(path, max_chars=max_chars)

    @server.tool()
    def obsidian_status() -> dict:
        """Return vault, document count, change count and index backend."""
        return service.status()

    @server.tool()
    def obsidian_append(filename: str, content: str, title: str | None = None) -> dict:
        """Append Markdown only under inbox/ and record the write in MySQL."""
        return service.append_inbox(filename, content, title=title)

    return server


def _run_http(server: MCPServer, host: str, port: int) -> None:
    app = server.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        host=host,
    )
    config = uvicorn.Config(app, host=host, port=port, log_level="info")
    uvicorn.Server(config).run()


def main() -> None:
    config = Config.load()
    server = create_server(KnowledgeService.from_config(config))
    if config.mcp_transport == "streamable-http":
        _run_http(server, config.mcp_host, config.mcp_port)
    else:
        server.run("stdio")


if __name__ == "__main__":
    main()
