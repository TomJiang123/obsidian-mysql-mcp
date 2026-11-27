from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from obsidian_mysql_mcp.models import Note
from obsidian_mysql_mcp.repository import MemoryRepository
from obsidian_mysql_mcp.scanner import document_id_for_path
from obsidian_mysql_mcp.sync import TOMBSTONE_HASH, SyncEngine


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _note(path: str, text: str, document_id: str | None = None) -> Note:
    return Note(
        document_id=document_id or document_id_for_path(path),
        path=path,
        title=Path(path).stem,
        body=text,
        content_hash=_hash(text),
        revision=1,
        size_bytes=len(text.encode("utf-8")),
        modified_ns=1,
    )


def _seed(repository: MemoryRepository, path: str, text: str) -> Note:
    note = _note(path, text)
    repository.upsert(note, "create")
    repository.set_baseline(note.document_id, note.content_hash, path)
    repository.changes.clear()
    return note


def _remote_update(repository: MemoryRepository, note: Note, text: str) -> None:
    repository.notes[note.document_id] = _note(note.path, text, note.document_id)
    repository.changes.clear()


def _state(repository, vault: Path, document_id: str, path: str):
    target = vault / path
    remote = repository.find_by_id(document_id)
    baseline = repository.get_baseline(document_id)
    return {
        "markdown": target.read_text(encoding="utf-8") if target.exists() else None,
        "remote_body": remote.body if remote else None,
        "remote_hash": remote.content_hash if remote else None,
        "baseline_hash": baseline.base_hash if baseline else None,
        "changes": len(repository.changes),
        "conflicts": len(repository.unresolved_conflicts()),
        "audits": len(repository.audits),
    }


def test_clean_local_update_indexes_mysql(tmp_path: Path):
    repository = MemoryRepository()
    remote = _seed(repository, "wiki/page.md", "base")
    local = "local edit\n"
    (tmp_path / "wiki").mkdir()
    (tmp_path / "wiki" / "page.md").write_text(local, encoding="utf-8")

    engine = SyncEngine(repository, str(tmp_path))
    plan = engine.plan()
    result = engine.apply(plan)

    state = _state(repository, tmp_path, remote.document_id, remote.path)
    assert result == ["index_markdown"]
    assert state["markdown"] == local
    assert state["remote_body"] == local
    assert state["remote_hash"] == _hash(local)
    assert state["baseline_hash"] == _hash(local)
    assert state["changes"] == 1
    assert state["conflicts"] == 0
    assert state["audits"] == 0


def test_clean_remote_update_publishes_markdown(tmp_path: Path):
    repository = MemoryRepository()
    remote = _seed(repository, "wiki/page.md", "base")
    (tmp_path / "wiki").mkdir()
    (tmp_path / "wiki" / "page.md").write_text("base", encoding="utf-8")
    published = "remote edit\n"
    _remote_update(repository, remote, published)

    engine = SyncEngine(repository, str(tmp_path))
    plan = engine.plan()
    result = engine.apply(plan)

    state = _state(repository, tmp_path, remote.document_id, remote.path)
    assert result == ["publish_markdown"]
    assert state["markdown"] == published
    assert state["remote_body"] == published
    assert state["remote_hash"] == _hash(published)
    assert state["baseline_hash"] == _hash(published)
    assert state["changes"] == 1
    assert state["conflicts"] == 0
    assert state["audits"] == 1


def test_remote_update_preserves_frontmatter(tmp_path: Path):
    repository = MemoryRepository()
    path = "wiki/page.md"
    original = (
        "---\n"
        "document_id: stable-id\n"
        "title: Original\n"
        "tags:\n"
        "  - test\n"
        "---\n"
        "old body\n"
    )
    document_id = "stable-id"
    raw_hash = _hash(original)
    repository.notes[document_id] = Note(
        document_id=document_id,
        path=path,
        title="Original",
        body="old body\n",
        content_hash=raw_hash,
        revision=1,
        size_bytes=len(original.encode("utf-8")),
        modified_ns=1,
    )
    repository.set_baseline(document_id, raw_hash, path)
    (tmp_path / "wiki").mkdir()
    (tmp_path / path).write_text(original, encoding="utf-8")
    published = "remote update\n"
    repository.notes[document_id] = Note(
        document_id=document_id,
        path=path,
        title="Original",
        body=published,
        content_hash=_hash(published),
        revision=2,
        size_bytes=len(published.encode("utf-8")),
        modified_ns=2,
    )

    engine = SyncEngine(repository, str(tmp_path))
    plan = engine.plan()
    result = engine.apply(plan)

    expected = original.split("---\nold body\n", 1)[0] + "---\n" + published
    state = _state(repository, tmp_path, document_id, path)
    assert result == ["publish_markdown"]
    assert state["markdown"] == expected
    assert "document_id: stable-id\n" in state["markdown"]
    assert "title: Original\n" in state["markdown"]
    assert "  - test\n" in state["markdown"]
    assert state["remote_body"] == published
    assert state["remote_hash"] == _hash(expected)
    assert state["baseline_hash"] == _hash(expected)
    assert state["changes"] == 1
    assert state["conflicts"] == 0
    assert state["audits"] == 1


def test_both_sides_converge_without_write(tmp_path: Path):
    repository = MemoryRepository()
    remote = _seed(repository, "wiki/page.md", "base")
    (tmp_path / "wiki").mkdir()
    converged = "same edit\n"
    (tmp_path / "wiki" / "page.md").write_text(converged, encoding="utf-8")
    _remote_update(repository, remote, converged)

    before = (tmp_path / "wiki" / "page.md").stat().st_mtime_ns
    engine = SyncEngine(repository, str(tmp_path))
    plan = engine.plan()
    result = engine.apply(plan)

    state = _state(repository, tmp_path, remote.document_id, remote.path)
    assert result == ["converged"]
    assert state["markdown"] == converged
    assert (tmp_path / "wiki" / "page.md").stat().st_mtime_ns == before
    assert state["remote_body"] == converged
    assert state["remote_hash"] == _hash(converged)
    assert state["baseline_hash"] == _hash(converged)
    assert state["changes"] == 0
    assert state["conflicts"] == 0
    assert state["audits"] == 0


def test_divergent_edits_create_conflict_without_write(tmp_path: Path):
    repository = MemoryRepository()
    remote = _seed(repository, "wiki/page.md", "base")
    (tmp_path / "wiki").mkdir()
    local = "local edit\n"
    (tmp_path / "wiki" / "page.md").write_text(local, encoding="utf-8")
    published = "remote edit\n"
    _remote_update(repository, remote, published)

    engine = SyncEngine(repository, str(tmp_path))
    plan = engine.plan()
    result = engine.apply(plan)

    state = _state(repository, tmp_path, remote.document_id, remote.path)
    assert result == ["conflict_divergent_edits"]
    assert state["markdown"] == local
    assert state["remote_body"] == published
    assert state["remote_hash"] == _hash(published)
    assert state["baseline_hash"] == _hash("base")
    assert state["changes"] == 0
    assert state["conflicts"] == 1
    assert state["audits"] == 0


def test_rename_preserves_document_id(tmp_path: Path):
    repository = MemoryRepository()
    remote = _seed(repository, "wiki/old.md", "base")
    (tmp_path / "wiki").mkdir()
    (tmp_path / "wiki" / "new.md").write_text("base", encoding="utf-8")

    engine = SyncEngine(repository, str(tmp_path))
    plan = engine.plan()
    result = engine.apply(plan)

    state = _state(repository, tmp_path, remote.document_id, "wiki/new.md")
    assert result == ["rename"]
    assert state["markdown"] == "base"
    assert state["remote_body"] == "base"
    assert state["remote_hash"] == _hash("base")
    assert state["baseline_hash"] == _hash("base")
    assert repository.find_by_id(remote.document_id).path == "wiki/new.md"
    assert state["changes"] == 1
    assert state["conflicts"] == 0
    assert state["audits"] == 0


def test_ambiguous_rename_creates_conflict(tmp_path: Path):
    repository = MemoryRepository()
    remote = _seed(repository, "wiki/old.md", "base")
    (tmp_path / "wiki").mkdir()
    (tmp_path / "wiki" / "one.md").write_text("base", encoding="utf-8")
    (tmp_path / "wiki" / "two.md").write_text("base", encoding="utf-8")

    engine = SyncEngine(repository, str(tmp_path))
    plan = engine.plan()
    result = engine.apply(plan)

    state = _state(repository, tmp_path, remote.document_id, "wiki/old.md")
    assert result == ["conflict_rename_ambiguous"]
    assert state["markdown"] is None
    assert state["remote_body"] == "base"
    assert state["remote_hash"] == _hash("base")
    assert state["baseline_hash"] == _hash("base")
    assert repository.find_by_id(remote.document_id).path == "wiki/old.md"
    assert state["changes"] == 0
    assert state["conflicts"] == 1
    assert state["audits"] == 0


def test_local_delete_soft_deletes_mysql(tmp_path: Path):
    repository = MemoryRepository()
    remote = _seed(repository, "wiki/page.md", "base")
    (tmp_path / "wiki").mkdir()

    engine = SyncEngine(repository, str(tmp_path))
    plan = engine.plan()
    result = engine.apply(plan)

    state = _state(repository, tmp_path, remote.document_id, remote.path)
    assert result == ["soft_delete_mysql"]
    assert state["markdown"] is None
    assert state["remote_body"] is None
    assert state["remote_hash"] is None
    assert state["baseline_hash"] == TOMBSTONE_HASH
    assert state["changes"] == 1
    assert state["conflicts"] == 0
    assert state["audits"] == 0


def test_remote_delete_requires_manual_resolution_initially(tmp_path: Path):
    repository = MemoryRepository()
    remote = _seed(repository, "wiki/page.md", "base")
    (tmp_path / "wiki").mkdir()
    (tmp_path / "wiki" / "page.md").write_text("base", encoding="utf-8")
    repository.mark_deleted(remote.document_id, remote.path)
    repository.changes.clear()

    engine = SyncEngine(repository, str(tmp_path))
    plan = engine.plan()
    result = engine.apply(plan)

    state = _state(repository, tmp_path, remote.document_id, remote.path)
    assert result == ["conflict_remote_delete"]
    assert state["markdown"] == "base"
    assert state["remote_body"] is None
    assert state["remote_hash"] is None
    assert state["baseline_hash"] == _hash("base")
    assert state["changes"] == 0
    assert state["conflicts"] == 1
    assert state["audits"] == 0


def test_delete_edit_conflict_modifies_neither_source(tmp_path: Path):
    repository = MemoryRepository()
    remote = _seed(repository, "wiki/page.md", "base")
    (tmp_path / "wiki").mkdir()
    local = "local edit\n"
    (tmp_path / "wiki" / "page.md").write_text(local, encoding="utf-8")
    repository.mark_deleted(remote.document_id, remote.path)
    repository.changes.clear()

    engine = SyncEngine(repository, str(tmp_path))
    plan = engine.plan()
    result = engine.apply(plan)

    state = _state(repository, tmp_path, remote.document_id, remote.path)
    assert result == ["conflict_delete_edit"]
    assert state["markdown"] == local
    assert state["remote_body"] is None
    assert state["remote_hash"] is None
    assert state["baseline_hash"] == _hash("base")
    assert state["changes"] == 0
    assert state["conflicts"] == 1
    assert state["audits"] == 0


def test_both_sides_delete_records_tombstone(tmp_path: Path):
    repository = MemoryRepository()
    remote = _seed(repository, "wiki/page.md", "base")
    (tmp_path / "wiki").mkdir()
    repository.mark_deleted(remote.document_id, remote.path)
    repository.changes.clear()

    engine = SyncEngine(repository, str(tmp_path))
    plan = engine.plan()
    result = engine.apply(plan)

    state = _state(repository, tmp_path, remote.document_id, remote.path)
    assert result == ["tombstone"]
    assert state["markdown"] is None
    assert state["remote_body"] is None
    assert state["remote_hash"] is None
    assert state["baseline_hash"] == TOMBSTONE_HASH
    assert state["changes"] == 1
    assert state["conflicts"] == 0
    assert state["audits"] == 0


def test_path_traversal_is_rejected_before_write(tmp_path: Path):
    repository = MemoryRepository()
    remote = _seed(repository, "wiki/page.md", "base")
    repository.set_baseline(remote.document_id, remote.content_hash, "../outside.md")
    outside = tmp_path.parent / "outside.md"
    if outside.exists():
        outside.unlink()

    engine = SyncEngine(repository, str(tmp_path))
    plan = engine.plan()
    with pytest.raises(ValueError, match="traversal"):
        engine.apply(plan)

    state = _state(repository, tmp_path, remote.document_id, remote.path)
    assert [action.kind for action in plan.actions] == ["reject_path_traversal"]
    assert not outside.exists()
    assert state["markdown"] is None
    assert state["remote_body"] == "base"
    assert state["remote_hash"] == _hash("base")
    assert state["baseline_hash"] == _hash("base")
    assert state["changes"] == 0
    assert state["conflicts"] == 0
    assert state["audits"] == 0


def test_source_changed_after_plan_is_rejected(tmp_path: Path):
    repository = MemoryRepository()
    remote = _seed(repository, "wiki/page.md", "base")
    (tmp_path / "wiki").mkdir()
    (tmp_path / "wiki" / "page.md").write_text("base", encoding="utf-8")
    _remote_update(repository, remote, "remote edit\n")

    engine = SyncEngine(repository, str(tmp_path))
    plan = engine.plan()
    (tmp_path / "wiki" / "page.md").write_text("changed after plan\n", encoding="utf-8")
    with pytest.raises(ValueError, match="changed after planning"):
        engine.apply(plan)

    state = _state(repository, tmp_path, remote.document_id, remote.path)
    assert [action.kind for action in plan.actions] == ["publish_markdown"]
    assert state["markdown"] == "changed after plan\n"
    assert state["remote_body"] == "remote edit\n"
    assert state["remote_hash"] == _hash("remote edit\n")
    assert state["baseline_hash"] == _hash("base")
    assert state["changes"] == 0
    assert state["conflicts"] == 0
    assert state["audits"] == 0
    assert len(repository.journal) == 0


def test_remote_changed_after_plan_is_rejected(tmp_path: Path):
    repository = MemoryRepository()
    remote = _seed(repository, "wiki/page.md", "base")
    (tmp_path / "wiki").mkdir()
    (tmp_path / "wiki" / "page.md").write_text("base", encoding="utf-8")
    _remote_update(repository, remote, "remote edit\n")

    engine = SyncEngine(repository, str(tmp_path))
    plan = engine.plan()
    repository.notes[remote.document_id] = _note(
        remote.path, "later remote edit\n", remote.document_id
    )
    with pytest.raises(ValueError, match="remote changed after planning"):
        engine.apply(plan)

    state = _state(repository, tmp_path, remote.document_id, remote.path)
    assert [action.kind for action in plan.actions] == ["publish_markdown"]
    assert state["markdown"] == "base"
    assert state["remote_body"] == "later remote edit\n"
    assert state["remote_hash"] == _hash("later remote edit\n")
    assert state["baseline_hash"] == _hash("base")
    assert state["changes"] == 0
    assert state["conflicts"] == 0
    assert state["audits"] == 0
    assert repository.journal == []


class CommitFailingRepository(MemoryRepository):
    def commit_sync(self, *args, **kwargs):
        raise RuntimeError("simulated MySQL commit failure")


class CommitThenFailRepository(MemoryRepository):
    def commit_sync(self, *args, **kwargs):
        super().commit_sync(*args, **kwargs)
        raise RuntimeError("simulated post-commit response failure")


class RemoteRaceRepository(MemoryRepository):
    def __init__(self):
        super().__init__()
        self.raced = False

    def commit_sync(
        self, note, change_type, document_id, base_hash, base_path, **kwargs
    ):
        if not self.raced:
            self.raced = True
            self.notes[document_id] = _note(
                note.path, "concurrent remote\n", document_id
            )
        return super().commit_sync(
            note, change_type, document_id, base_hash, base_path, **kwargs
        )


def test_mysql_commit_failure_preserves_markdown(tmp_path: Path):
    repository = CommitFailingRepository()
    remote = _seed(repository, "wiki/page.md", "base")
    (tmp_path / "wiki").mkdir()
    (tmp_path / "wiki" / "page.md").write_text("base", encoding="utf-8")
    _remote_update(repository, remote, "remote edit\n")

    engine = SyncEngine(repository, str(tmp_path))
    plan = engine.plan()
    with pytest.raises(RuntimeError, match="simulated MySQL commit failure"):
        engine.apply(plan)

    state = _state(repository, tmp_path, remote.document_id, remote.path)
    assert [action.kind for action in plan.actions] == ["publish_markdown"]
    assert state["markdown"] == "remote edit\n"
    assert state["remote_body"] == "remote edit\n"
    assert state["remote_hash"] == _hash("remote edit\n")
    assert state["baseline_hash"] == _hash("base")
    assert state["changes"] == 0
    assert state["conflicts"] == 0
    assert state["audits"] == 0
    assert len(repository.journal) == 1
    assert repository.journal[0]["status"] == "mysql_commit_failed"


def test_remote_race_during_publish_does_not_overwrite_mysql(tmp_path: Path):
    repository = RemoteRaceRepository()
    remote = _seed(repository, "wiki/page.md", "base")
    (tmp_path / "wiki").mkdir()
    (tmp_path / "wiki" / "page.md").write_text("base", encoding="utf-8")
    _remote_update(repository, remote, "remote edit\n")

    engine = SyncEngine(repository, str(tmp_path))
    plan = engine.plan()
    with pytest.raises(ValueError, match="remote changed during sync commit"):
        engine.apply(plan)

    state = _state(repository, tmp_path, remote.document_id, remote.path)
    assert [action.kind for action in plan.actions] == ["publish_markdown"]
    assert state["markdown"] == "remote edit\n"
    assert state["remote_body"] == "concurrent remote\n"
    assert state["baseline_hash"] == _hash("base")
    assert state["changes"] == 0
    assert state["conflicts"] == 0
    assert state["audits"] == 0
    assert repository.journal[0]["status"] == "mysql_commit_failed"


class DeleteRaceRepository(MemoryRepository):
    def __init__(self):
        super().__init__()
        self.raced = False

    def delete_sync_document(self, *args, **kwargs):
        if not self.raced:
            self.raced = True
            document_id = args[0]
            note = self.notes[document_id]
            self.notes[document_id] = _note(
                note.path, "concurrent remote\n", document_id
            )
        return super().delete_sync_document(*args, **kwargs)


def test_remote_race_during_delete_keeps_mysql_row(tmp_path: Path):
    repository = DeleteRaceRepository()
    remote = _seed(repository, "wiki/page.md", "base")
    (tmp_path / "wiki").mkdir()

    engine = SyncEngine(repository, str(tmp_path))
    plan = engine.plan()
    with pytest.raises(ValueError, match="remote changed during sync commit"):
        engine.apply(plan)

    state = _state(repository, tmp_path, remote.document_id, remote.path)
    assert [action.kind for action in plan.actions] == ["soft_delete_mysql"]
    assert state["remote_body"] == "concurrent remote\n"
    assert state["baseline_hash"] == _hash("base")
    assert state["changes"] == 0
    assert state["conflicts"] == 0


def test_sync_engine_does_not_write_outside_apply_command(tmp_path: Path):
    repository = MemoryRepository()
    remote = _seed(repository, "wiki/page.md", "base")
    target = tmp_path / "wiki" / "page.md"
    target.parent.mkdir()
    target.write_text("base", encoding="utf-8")
    _remote_update(repository, remote, "remote edit\n")

    plan = SyncEngine(repository, str(tmp_path)).plan()
    assert target.read_text(encoding="utf-8") == "base"
    assert plan.actions[0].kind == "publish_markdown"


def test_skip_only_apply_does_not_create_lock(tmp_path: Path):
    repository = MemoryRepository()
    _seed(repository, "wiki/page.md", "base")
    (tmp_path / "wiki").mkdir()
    (tmp_path / "wiki" / "page.md").write_text("base", encoding="utf-8")

    engine = SyncEngine(repository, str(tmp_path))
    result = engine.apply(engine.plan())

    assert result == ["skip"]
    assert not (tmp_path / ".obsidian-mysql-sync.lock").exists()


def test_completed_commit_is_not_marked_failed(tmp_path: Path):
    repository = CommitThenFailRepository()
    remote = _seed(repository, "wiki/page.md", "base")
    (tmp_path / "wiki").mkdir()
    (tmp_path / "wiki" / "page.md").write_text("base", encoding="utf-8")
    _remote_update(repository, remote, "remote edit\n")

    engine = SyncEngine(repository, str(tmp_path))
    with pytest.raises(RuntimeError, match="post-commit"):
        engine.apply(engine.plan())

    assert repository.journal[0]["status"] == "complete"


def test_identity_conflict_does_not_overwrite_either_path(tmp_path: Path):
    repository = MemoryRepository()
    remote = _seed(repository, "wiki/old.md", "base")
    (tmp_path / "wiki").mkdir()
    (tmp_path / "wiki" / "new.md").write_text(
        "---\ndocument_id: someone-else\n---\nbase", encoding="utf-8"
    )
    expected_hash = hashlib.sha256(
        (tmp_path / "wiki" / "new.md").read_text(encoding="utf-8").encode("utf-8")
    ).hexdigest()
    repository.set_baseline(remote.document_id, expected_hash, "wiki/old.md")

    plan = SyncEngine(repository, str(tmp_path)).plan()
    result = SyncEngine(repository, str(tmp_path)).apply(plan)

    state = _state(repository, tmp_path, remote.document_id, "wiki/old.md")
    assert result == ["conflict_identity"]
    assert state["markdown"] is None
    assert state["remote_body"] == "base"
    assert state["baseline_hash"] == expected_hash
    assert state["changes"] == 0
    assert state["conflicts"] == 1
    assert state["audits"] == 0


def test_rename_source_changed_after_plan_is_rejected(tmp_path: Path):
    repository = MemoryRepository()
    remote = _seed(repository, "wiki/old.md", "base")
    (tmp_path / "wiki").mkdir()
    target = tmp_path / "wiki" / "new.md"
    target.write_text("base", encoding="utf-8")
    engine = SyncEngine(repository, str(tmp_path))
    plan = engine.plan()
    target.write_text("changed after plan\n", encoding="utf-8")

    with pytest.raises(ValueError, match="changed after planning"):
        engine.apply(plan)

    assert repository.find_by_id(remote.document_id).path == "wiki/old.md"
    assert repository.get_baseline(remote.document_id).base_path == "wiki/old.md"


def test_index_source_changed_after_plan_is_rejected(tmp_path: Path):
    repository = MemoryRepository()
    remote = _seed(repository, "wiki/page.md", "base")
    (tmp_path / "wiki").mkdir()
    target = tmp_path / "wiki" / "page.md"
    target.write_text("local edit\n", encoding="utf-8")
    engine = SyncEngine(repository, str(tmp_path))
    plan = engine.plan()
    target.write_text("changed after plan\n", encoding="utf-8")

    with pytest.raises(ValueError, match="changed after planning"):
        engine.apply(plan)

    assert repository.find_by_id(remote.document_id).body == "base"
    assert repository.get_baseline(remote.document_id).base_hash == _hash("base")


def test_incomplete_journal_blocks_apply_until_manual_recovery(tmp_path: Path):
    repository = MemoryRepository()
    remote = _seed(repository, "wiki/page.md", "base")
    (tmp_path / "wiki").mkdir()
    (tmp_path / "wiki" / "page.md").write_text("base", encoding="utf-8")
    _remote_update(repository, remote, "remote edit\n")
    repository.add_journal("wiki/page.md", _hash("base"), _hash("remote edit\n"), "markdown_replaced")

    engine = SyncEngine(repository, str(tmp_path))
    plan = engine.plan()
    with pytest.raises(RuntimeError, match="manual recovery"):
        engine.apply(plan)

    assert (tmp_path / "wiki" / "page.md").read_text(encoding="utf-8") == "base"
