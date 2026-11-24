from pathlib import Path

from obsidian_mysql_mcp.repository import MemoryRepository
from obsidian_mysql_mcp.service import KnowledgeService


def test_append_is_confined_to_inbox(tmp_path: Path):
    vault = tmp_path / "vault"
    vault.mkdir()
    service = KnowledgeService(MemoryRepository(), str(vault))
    result = service.append_inbox("daily", "hello", title="Daily")
    assert result["path"] == "inbox/daily.md"
    assert (vault / "inbox" / "daily.md").read_text(encoding="utf-8") == "# Daily\n\nhello\n"
    assert service.search("hello")[0]["path"] == "inbox/daily.md"


def test_traversal_is_rejected(tmp_path: Path):
    service = KnowledgeService(MemoryRepository(), str(tmp_path))
    try:
        service.append_inbox("../outside", "bad")
    except ValueError:
        pass
    else:
        raise AssertionError("path traversal should fail")


def test_scan_result_reports_duration(tmp_path: Path):
    (tmp_path / "note.md").write_text("text", encoding="utf-8")
    service = KnowledgeService(MemoryRepository(), str(tmp_path))
    result = service.reindex(full=True)
    assert result.duration_ms is not None
    assert result.duration_ms >= 0
