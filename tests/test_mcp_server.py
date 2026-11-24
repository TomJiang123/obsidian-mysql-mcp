import anyio

from obsidian_mysql_mcp.mcp_server import create_server
from obsidian_mysql_mcp.repository import MemoryRepository
from obsidian_mysql_mcp.service import KnowledgeService


def test_mcp_tools_are_registered_and_read_status(tmp_path):
    server = create_server(KnowledgeService(MemoryRepository(), str(tmp_path)))

    async def checks():
        tools = await server.list_tools()
        names = {tool.name for tool in tools}
        assert names == {
            "obsidian_search",
            "obsidian_read",
            "obsidian_status",
            "obsidian_append",
        }
        return await server.call_tool("obsidian_status", {})

    result = anyio.run(checks)
    assert "backend" in str(result)


def test_search_and_append_use_the_same_service(tmp_path):
    from obsidian_mysql_mcp.mcp_server import create_server

    service = KnowledgeService(MemoryRepository(), str(tmp_path))
    server = create_server(service)

    async def exercise():
        await server.call_tool(
            "obsidian_append",
            {"filename": "mcp-note", "content": "MCP content", "title": "MCP"},
        )
        return await server.call_tool("obsidian_search", {"query": "MCP", "limit": 5})

    result = anyio.run(exercise)
    assert "inbox/mcp-note.md" in str(result)
