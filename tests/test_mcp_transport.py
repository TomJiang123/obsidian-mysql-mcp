from starlette.testclient import TestClient

from obsidian_mysql_mcp.mcp_server import create_server
from obsidian_mysql_mcp.repository import MemoryRepository
from obsidian_mysql_mcp.service import KnowledgeService


def test_health_and_mcp_share_app_lifespan(tmp_path):
    service = KnowledgeService(MemoryRepository(), str(tmp_path))
    app = create_server(service).streamable_http_app(
        streamable_http_path="/mcp", stateless_http=True, host="127.0.0.1"
    )
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        health = client.get("/health")
        response = client.post(
            "/mcp",
            headers={
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
            },
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "pytest", "version": "1.0"},
                },
            },
        )

    assert health.status_code == 200
    assert health.json() == {"ok": True, "mcp_path": "/mcp"}
    assert response.status_code == 200
    assert "obsidian-mysql-mcp" in response.text
    assert "Task group is not initialized" not in response.text
