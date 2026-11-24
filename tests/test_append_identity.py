from pathlib import Path

from obsidian_mysql_mcp.repository import MemoryRepository
from obsidian_mysql_mcp.service import KnowledgeService


def test_repeated_append_keeps_document_id(tmp_path: Path):
    repository = MemoryRepository()
    service = KnowledgeService(repository, str(tmp_path))
    first = service.append_inbox("log", "first")
    second = service.append_inbox("log", "second")
    assert first["document_id"] == second["document_id"]
