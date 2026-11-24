from pathlib import Path

from obsidian_mysql_mcp.indexer import Indexer
from obsidian_mysql_mcp.repository import MemoryRepository


def test_full_scan_is_stable_across_repeated_runs(tmp_path: Path):
    (tmp_path / "a.md").write_text("alpha", encoding="utf-8")
    (tmp_path / "b.md").write_text("beta", encoding="utf-8")
    repository = MemoryRepository()
    indexer = Indexer(repository, str(tmp_path))
    first = indexer.scan(full=True).as_dict()
    second = indexer.scan(full=True).as_dict()
    assert first["created"] == 2
    assert second["skipped"] == 2
    assert repository.status()["documents"] == 2
