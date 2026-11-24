from pathlib import Path

from obsidian_mysql_mcp.indexer import Indexer
from obsidian_mysql_mcp.repository import MemoryRepository


def test_full_scan_keeps_existing_identity_and_revision(tmp_path: Path):
    note = tmp_path / "note.md"
    note.write_text("first", encoding="utf-8")
    repository = MemoryRepository()
    indexer = Indexer(repository, str(tmp_path))
    indexer.scan()
    before = repository.find_by_path("note.md")

    result = indexer.scan(full=True)
    after = repository.find_by_path("note.md")

    assert result.skipped == 1
    assert after.document_id == before.document_id
    assert after.revision == before.revision
