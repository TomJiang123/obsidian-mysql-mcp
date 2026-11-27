import anyio

from obsidian_mysql_mcp.mcp_server import create_server
from obsidian_mysql_mcp.repository import MemoryRepository
from obsidian_mysql_mcp.service import KnowledgeService


def test_module_entry_point_starts_the_stdio_server(tmp_path):
    import json
    import os
    import subprocess
    import sys
    from pathlib import Path

    source_root = Path(__file__).resolve().parents[1] / "src"
    env = {
        **os.environ,
        "PYTHONPATH": str(source_root),
        "PYTHONUTF8": "1",
        "OBSIDIAN_VAULT_PATH": str(tmp_path),
        "OBSIDIAN_MYSQL_PASSWORD": "unused",
    }
    request = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "pytest", "version": "1"},
        },
    }
    completed = subprocess.run(
        [sys.executable, "-m", "obsidian_mysql_mcp.mcp_server"],
        input=json.dumps(request) + "\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        env=env,
    )

    assert completed.returncode == 0, completed.stderr
    assert '"serverInfo"' in completed.stdout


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
