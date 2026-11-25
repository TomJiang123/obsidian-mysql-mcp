from pathlib import Path

from obsidian_mysql_mcp.indexer import Indexer
from obsidian_mysql_mcp.repository import MemoryRepository


def test_scan_is_idempotent_and_tracks_updates(tmp_path: Path):
    file = tmp_path / "note.md"
    file.write_text("first", encoding="utf-8")
    repository = MemoryRepository()
    indexer = Indexer(repository, str(tmp_path))
    assert indexer.scan().created == 1
    assert indexer.scan().skipped == 1
    file.write_text("second", encoding="utf-8")
    assert indexer.scan().updated == 1
    assert repository.find_by_path("note.md").revision == 2


def test_rename_keeps_document_id(tmp_path: Path):
    file = tmp_path / "old.md"
    file.write_text("stable content", encoding="utf-8")
    repository = MemoryRepository()
    indexer = Indexer(repository, str(tmp_path))
    indexer.scan()
    original_id = repository.find_by_path("old.md").document_id
    file.rename(tmp_path / "new.md")
    result = indexer.scan()
    assert result.renamed == 1
    assert repository.find_by_path("new.md").document_id == original_id
    assert repository.get_meta("last_scan")


def test_deleted_file_is_soft_deleted_when_scan_is_healthy(tmp_path: Path):
    file = tmp_path / "note.md"
    file.write_text("content", encoding="utf-8")
    repository = MemoryRepository()
    indexer = Indexer(repository, str(tmp_path))
    indexer.scan()
    file.unlink()
    assert indexer.scan(full=True).deleted == 1
    assert repository.status()["documents"] == 0


def test_unchanged_scan_does_not_rewrite_baselines(tmp_path: Path):
    (tmp_path / "note.md").write_text("content", encoding="utf-8")

    class CountingRepository(MemoryRepository):
        batches = []

        def apply_index_batch(self, writes, deletes):
            self.batches.append((list(writes), list(deletes)))
            super().apply_index_batch(writes, deletes)

    repository = CountingRepository()
    indexer = Indexer(repository, str(tmp_path))
    indexer.scan()
    indexer.scan()

    assert repository.batches[-1] == ([], [])
