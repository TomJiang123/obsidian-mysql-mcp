from __future__ import annotations

import hashlib
import os
import uuid
from pathlib import Path

import pymysql
import pytest

from obsidian_mysql_mcp.models import Note, TOMBSTONE_HASH
from obsidian_mysql_mcp.repository import MySQLRepository
from obsidian_mysql_mcp.scanner import document_id_for_path
from obsidian_mysql_mcp.sync import SyncEngine


pytestmark = pytest.mark.skipif(
    os.environ.get("OBSIDIAN_MYSQL_E2E") != "1",
    reason="set OBSIDIAN_MYSQL_E2E=1 and MySQL E2E credentials to run",
)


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


@pytest.fixture
def mysql_repo(tmp_path: Path):
    host = os.environ.get("OBSIDIAN_MYSQL_E2E_HOST", "127.0.0.1")
    port = int(os.environ.get("OBSIDIAN_MYSQL_E2E_PORT", "3306"))
    user = os.environ.get("OBSIDIAN_MYSQL_E2E_USER", "root")
    password = os.environ.get("OBSIDIAN_MYSQL_E2E_PASSWORD", "")
    database = f"obsidian_mysql_e2e_{uuid.uuid4().hex}"
    repository = MySQLRepository(
        host=host,
        port=port,
        user=user,
        password=password,
        database=database,
    )
    repository.ensure_database()
    repository.ensure_schema()
    vault = tmp_path / "vault"
    vault.mkdir()
    try:
        yield repository, vault
    finally:
        connection = pymysql.connect(
            host=host,
            port=port,
            user=user,
            password=password,
            autocommit=True,
        )
        try:
            with connection.cursor() as cursor:
                cursor.execute(f"DROP DATABASE IF EXISTS `{database}`")
        finally:
            connection.close()


def _seed(repository: MySQLRepository, path: str, text: str) -> Note:
    note = _note(path, text)
    repository.upsert(note, "create")
    repository.set_baseline(note.document_id, note.content_hash, path)
    _clear_activity(repository)
    return note


def _remote_update(repository: MySQLRepository, note: Note, text: str) -> None:
    repository.upsert(_note(note.path, text, note.document_id), "update")
    _clear_activity(repository)


def _clear_activity(repository: MySQLRepository) -> None:
    with repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute("DELETE FROM sync_changes")
        cursor.execute("DELETE FROM write_audit")
        cursor.execute("DELETE FROM sync_conflicts")
        connection.commit()


def _state(repository, vault: Path, document_id: str, path: str) -> dict:
    target = vault / path
    remote = repository.find_by_id(document_id)
    baseline = repository.get_baseline(document_id)
    with repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT COUNT(*) AS count FROM sync_changes")
        changes = int(cursor.fetchone()["count"])
        cursor.execute(
            "SELECT COUNT(*) AS count FROM sync_conflicts WHERE resolved_at IS NULL"
        )
        conflicts = int(cursor.fetchone()["count"])
        cursor.execute("SELECT COUNT(*) AS count FROM write_audit")
        audits = int(cursor.fetchone()["count"])
    return {
        "markdown": target.read_text(encoding="utf-8") if target.exists() else None,
        "remote_body": remote.body if remote else None,
        "remote_hash": remote.content_hash if remote else None,
        "baseline_hash": baseline.base_hash if baseline else None,
        "changes": changes,
        "conflicts": conflicts,
        "audits": audits,
    }


def _apply(repository: MySQLRepository, vault: Path):
    engine = SyncEngine(repository, str(vault))
    plan = engine.plan()
    return plan, engine.apply(plan)


def test_clean_local_update_indexes_mysql(mysql_repo):
    repository, vault = mysql_repo
    remote = _seed(repository, "wiki/page.md", "base")
    (vault / "wiki").mkdir()
    local = "local edit\n"
    (vault / "wiki/page.md").write_text(local, encoding="utf-8")

    plan, result = _apply(repository, vault)
    state = _state(repository, vault, remote.document_id, remote.path)

    assert [action.kind for action in plan.actions] == ["index_markdown"]
    assert result == ["index_markdown"]
    assert state["remote_body"] == local
    assert state["remote_hash"] == _hash(local)
    assert state["baseline_hash"] == _hash(local)
    assert state["changes"] == 1
    assert state["conflicts"] == 0
    assert state["audits"] == 0


def test_skip_only_plan_applies_without_lock(mysql_repo):
    repository, vault = mysql_repo
    remote = _seed(repository, "wiki/page.md", "base")
    (vault / "wiki").mkdir()
    (vault / "wiki/page.md").write_text("base", encoding="utf-8")

    engine = SyncEngine(repository, str(vault))
    plan = engine.plan()
    result = engine.apply(plan)

    assert [action.kind for action in plan.actions] == ["skip"]
    assert result == ["skip"]
    assert (vault / "wiki/page.md").read_text(encoding="utf-8") == "base"
    assert not (vault / ".obsidian-mysql-sync.lock").exists()


def test_clean_remote_update_publishes_markdown(mysql_repo):
    repository, vault = mysql_repo
    remote = _seed(repository, "wiki/page.md", "base")
    (vault / "wiki").mkdir()
    (vault / "wiki/page.md").write_text("base", encoding="utf-8")
    published = "remote edit\n"
    _remote_update(repository, remote, published)

    plan, result = _apply(repository, vault)
    state = _state(repository, vault, remote.document_id, remote.path)

    assert [action.kind for action in plan.actions] == ["publish_markdown"]
    assert result == ["publish_markdown"]
    assert state["markdown"] == published
    assert state["remote_body"] == published
    assert state["remote_hash"] == _hash(published)
    assert state["baseline_hash"] == _hash(published)
    assert state["changes"] == 1
    assert state["conflicts"] == 0
    assert state["audits"] == 1


def test_remote_update_preserves_frontmatter(mysql_repo):
    repository, vault = mysql_repo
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
    remote = Note(
        document_id=document_id,
        path=path,
        title="Original",
        body="old body\n",
        content_hash=_hash(original),
        revision=1,
        size_bytes=len(original.encode("utf-8")),
        modified_ns=1,
    )
    repository.upsert(remote, "create")
    repository.set_baseline(document_id, remote.content_hash, path)
    _clear_activity(repository)
    (vault / "wiki").mkdir()
    (vault / path).write_text(original, encoding="utf-8")
    published = "remote update\n"
    _remote_update(repository, remote, published)

    plan, result = _apply(repository, vault)
    expected = original.split("---\nold body\n", 1)[0] + "---\n" + published
    state = _state(repository, vault, document_id, path)
    assert [action.kind for action in plan.actions] == ["publish_markdown"]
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
    with repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            "SELECT replacement_hash, status FROM sync_apply_journal "
            "ORDER BY id DESC LIMIT 1"
        )
        journal = cursor.fetchone()
    assert journal["replacement_hash"] == _hash(expected)
    assert journal["status"] == "complete"


def test_both_sides_converge_without_write(mysql_repo):
    repository, vault = mysql_repo
    remote = _seed(repository, "wiki/page.md", "base")
    (vault / "wiki").mkdir()
    converged = "same edit\n"
    target = vault / "wiki/page.md"
    target.write_text(converged, encoding="utf-8")
    _remote_update(repository, remote, converged)
    before = target.stat().st_mtime_ns

    plan, result = _apply(repository, vault)
    state = _state(repository, vault, remote.document_id, remote.path)

    assert [action.kind for action in plan.actions] == ["converged"]
    assert result == ["converged"]
    assert target.stat().st_mtime_ns == before
    assert state["remote_hash"] == _hash(converged)
    assert state["baseline_hash"] == _hash(converged)
    assert state["changes"] == 0
    assert state["conflicts"] == 0
    assert state["audits"] == 0


def test_divergent_edits_create_conflict_without_write(mysql_repo):
    repository, vault = mysql_repo
    remote = _seed(repository, "wiki/page.md", "base")
    (vault / "wiki").mkdir()
    local = "local edit\n"
    published = "remote edit\n"
    (vault / "wiki/page.md").write_text(local, encoding="utf-8")
    _remote_update(repository, remote, published)

    plan, result = _apply(repository, vault)
    state = _state(repository, vault, remote.document_id, remote.path)

    assert [action.kind for action in plan.actions] == ["conflict_divergent_edits"]
    assert result == ["conflict_divergent_edits"]
    assert state["markdown"] == local
    assert state["remote_body"] == published
    assert state["baseline_hash"] == _hash("base")
    assert state["changes"] == 0
    assert state["conflicts"] == 1
    assert state["audits"] == 0


def test_rename_preserves_document_id(mysql_repo):
    repository, vault = mysql_repo
    remote = _seed(repository, "wiki/old.md", "base")
    (vault / "wiki").mkdir()
    (vault / "wiki/new.md").write_text("base", encoding="utf-8")

    plan, result = _apply(repository, vault)
    state = _state(repository, vault, remote.document_id, "wiki/new.md")

    assert [action.kind for action in plan.actions] == ["rename"]
    assert result == ["rename"]
    assert repository.find_by_id(remote.document_id).path == "wiki/new.md"
    assert state["baseline_hash"] == _hash("base")
    assert state["changes"] == 1
    assert state["conflicts"] == 0
    assert state["audits"] == 0


def test_ambiguous_rename_creates_conflict(mysql_repo):
    repository, vault = mysql_repo
    remote = _seed(repository, "wiki/old.md", "base")
    (vault / "wiki").mkdir()
    (vault / "wiki/one.md").write_text("base", encoding="utf-8")
    (vault / "wiki/two.md").write_text("base", encoding="utf-8")

    plan, result = _apply(repository, vault)
    state = _state(repository, vault, remote.document_id, "wiki/old.md")

    assert [action.kind for action in plan.actions] == ["conflict_rename_ambiguous"]
    assert result == ["conflict_rename_ambiguous"]
    assert repository.find_by_id(remote.document_id).path == "wiki/old.md"
    assert state["remote_body"] == "base"
    assert state["baseline_hash"] == _hash("base")
    assert state["changes"] == 0
    assert state["conflicts"] == 1
    assert state["audits"] == 0


def test_local_delete_soft_deletes_mysql(mysql_repo):
    repository, vault = mysql_repo
    remote = _seed(repository, "wiki/page.md", "base")
    (vault / "wiki").mkdir()

    plan, result = _apply(repository, vault)
    state = _state(repository, vault, remote.document_id, remote.path)

    assert [action.kind for action in plan.actions] == ["soft_delete_mysql"]
    assert result == ["soft_delete_mysql"]
    assert state["remote_body"] is None
    assert state["baseline_hash"] == TOMBSTONE_HASH
    assert state["changes"] == 1
    assert state["conflicts"] == 0
    assert state["audits"] == 0


def test_remote_race_during_delete_keeps_mysql_row(mysql_repo, monkeypatch):
    repository, vault = mysql_repo
    remote = _seed(repository, "wiki/page.md", "base")
    (vault / "wiki").mkdir()
    original_delete = repository.delete_sync_document
    raced = False

    def racing_delete(*args, **kwargs):
        nonlocal raced
        if not raced:
            raced = True
            _remote_update(repository, remote, "concurrent remote\n")
        return original_delete(*args, **kwargs)

    monkeypatch.setattr(repository, "delete_sync_document", racing_delete)
    engine = SyncEngine(repository, str(vault))
    plan = engine.plan()
    with pytest.raises(ValueError, match="remote changed during sync commit"):
        engine.apply(plan)
    state = _state(repository, vault, remote.document_id, remote.path)

    assert [action.kind for action in plan.actions] == ["soft_delete_mysql"]
    assert state["remote_body"] == "concurrent remote\n"
    assert state["baseline_hash"] == _hash("base")
    assert state["changes"] == 0
    assert state["conflicts"] == 0


def test_remote_delete_requires_manual_resolution_initially(mysql_repo):
    repository, vault = mysql_repo
    remote = _seed(repository, "wiki/page.md", "base")
    (vault / "wiki").mkdir()
    (vault / "wiki/page.md").write_text("base", encoding="utf-8")
    repository.mark_deleted(remote.document_id, remote.path)
    _clear_activity(repository)

    plan, result = _apply(repository, vault)
    state = _state(repository, vault, remote.document_id, remote.path)

    assert [action.kind for action in plan.actions] == ["conflict_remote_delete"]
    assert result == ["conflict_remote_delete"]
    assert state["markdown"] == "base"
    assert state["remote_body"] is None
    assert state["baseline_hash"] == _hash("base")
    assert state["changes"] == 0
    assert state["conflicts"] == 1
    assert state["audits"] == 0


def test_delete_edit_conflict_modifies_neither_source(mysql_repo):
    repository, vault = mysql_repo
    remote = _seed(repository, "wiki/page.md", "base")
    (vault / "wiki").mkdir()
    local = "local edit\n"
    (vault / "wiki/page.md").write_text(local, encoding="utf-8")
    repository.mark_deleted(remote.document_id, remote.path)
    _clear_activity(repository)

    plan, result = _apply(repository, vault)
    state = _state(repository, vault, remote.document_id, remote.path)

    assert [action.kind for action in plan.actions] == ["conflict_remote_delete"]
    assert result == ["conflict_delete_edit"]
    assert state["markdown"] == local
    assert state["remote_body"] is None
    assert state["baseline_hash"] == _hash("base")
    assert state["changes"] == 0
    assert state["conflicts"] == 1
    assert state["audits"] == 0


def test_both_sides_delete_records_tombstone(mysql_repo):
    repository, vault = mysql_repo
    remote = _seed(repository, "wiki/page.md", "base")
    (vault / "wiki").mkdir()
    repository.mark_deleted(remote.document_id, remote.path)
    _clear_activity(repository)

    plan, result = _apply(repository, vault)
    state = _state(repository, vault, remote.document_id, remote.path)

    assert [action.kind for action in plan.actions] == ["tombstone"]
    assert result == ["tombstone"]
    assert state["baseline_hash"] == TOMBSTONE_HASH
    assert state["changes"] == 1
    assert state["conflicts"] == 0
    assert state["audits"] == 0


def test_path_traversal_is_rejected_before_write(mysql_repo):
    repository, vault = mysql_repo
    remote = _seed(repository, "wiki/page.md", "base")
    repository.set_baseline(remote.document_id, remote.content_hash, "../outside.md")
    outside = vault.parent / "outside.md"
    if outside.exists():
        outside.unlink()

    engine = SyncEngine(repository, str(vault))
    plan = engine.plan()
    with pytest.raises(ValueError, match="traversal"):
        engine.apply(plan)
    state = _state(repository, vault, remote.document_id, remote.path)

    assert [action.kind for action in plan.actions] == ["reject_path_traversal"]
    assert not outside.exists()
    assert state["remote_body"] == "base"
    assert state["baseline_hash"] == _hash("base")
    assert state["changes"] == 0
    assert state["conflicts"] == 0
    assert state["audits"] == 0


def test_source_changed_after_plan_is_rejected(mysql_repo):
    repository, vault = mysql_repo
    remote = _seed(repository, "wiki/page.md", "base")
    (vault / "wiki").mkdir()
    target = vault / "wiki/page.md"
    target.write_text("base", encoding="utf-8")
    _remote_update(repository, remote, "remote edit\n")

    engine = SyncEngine(repository, str(vault))
    plan = engine.plan()
    target.write_text("changed after plan\n", encoding="utf-8")
    with pytest.raises(ValueError, match="changed after planning"):
        engine.apply(plan)
    state = _state(repository, vault, remote.document_id, remote.path)

    assert [action.kind for action in plan.actions] == ["publish_markdown"]
    assert state["markdown"] == "changed after plan\n"
    assert state["remote_body"] == "remote edit\n"
    assert state["baseline_hash"] == _hash("base")
    assert state["changes"] == 0
    assert state["conflicts"] == 0
    assert state["audits"] == 0
    with repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT COUNT(*) AS count FROM sync_apply_journal")
        assert int(cursor.fetchone()["count"]) == 0


def test_remote_changed_after_plan_is_rejected(mysql_repo):
    repository, vault = mysql_repo
    remote = _seed(repository, "wiki/page.md", "base")
    (vault / "wiki").mkdir()
    target = vault / "wiki/page.md"
    target.write_text("base", encoding="utf-8")
    _remote_update(repository, remote, "remote edit\n")

    engine = SyncEngine(repository, str(vault))
    plan = engine.plan()
    _remote_update(repository, remote, "later remote edit\n")
    with pytest.raises(ValueError, match="remote changed after planning"):
        engine.apply(plan)
    state = _state(repository, vault, remote.document_id, remote.path)

    assert [action.kind for action in plan.actions] == ["publish_markdown"]
    assert state["markdown"] == "base"
    assert state["remote_body"] == "later remote edit\n"
    assert state["remote_hash"] == _hash("later remote edit\n")
    assert state["baseline_hash"] == _hash("base")
    assert state["changes"] == 0
    assert state["conflicts"] == 0
    assert state["audits"] == 0
    with repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT COUNT(*) AS count FROM sync_apply_journal")
        assert int(cursor.fetchone()["count"]) == 0


def test_mysql_commit_failure_preserves_markdown(mysql_repo):
    repository, vault = mysql_repo
    remote = _seed(repository, "wiki/page.md", "base")
    (vault / "wiki").mkdir()
    (vault / "wiki/page.md").write_text("base", encoding="utf-8")
    published = "remote edit\n"
    _remote_update(repository, remote, published)
    with repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            "CREATE TRIGGER e2e_reject_sync_change BEFORE INSERT ON sync_changes "
            "FOR EACH ROW BEGIN "
            "IF NEW.document_id = %s THEN "
            "SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='simulated commit failure'; "
            "END IF; "
            "END",
            (remote.document_id,),
        )
        connection.commit()

    engine = SyncEngine(repository, str(vault))
    plan = engine.plan()
    with pytest.raises(pymysql.err.OperationalError, match="simulated commit failure"):
        engine.apply(plan)
    state = _state(repository, vault, remote.document_id, remote.path)
    with repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT status FROM sync_apply_journal")
        journal = cursor.fetchone()

    assert [action.kind for action in plan.actions] == ["publish_markdown"]
    assert state["markdown"] == published
    assert state["remote_body"] == published
    assert state["baseline_hash"] == _hash("base")
    assert state["changes"] == 0
    assert state["conflicts"] == 0
    assert state["audits"] == 0
    assert journal["status"] == "mysql_commit_failed"


def test_remote_race_during_publish_does_not_overwrite_mysql(mysql_repo, monkeypatch):
    repository, vault = mysql_repo
    remote = _seed(repository, "wiki/page.md", "base")
    (vault / "wiki").mkdir()
    (vault / "wiki/page.md").write_text("base", encoding="utf-8")
    _remote_update(repository, remote, "remote edit\n")
    original_commit = repository.commit_sync
    raced = False

    def racing_commit(*args, **kwargs):
        nonlocal raced
        if not raced:
            raced = True
            _remote_update(repository, remote, "concurrent remote\n")
        return original_commit(*args, **kwargs)

    monkeypatch.setattr(repository, "commit_sync", racing_commit)
    engine = SyncEngine(repository, str(vault))
    plan = engine.plan()
    with pytest.raises(ValueError, match="remote changed during sync commit"):
        engine.apply(plan)
    state = _state(repository, vault, remote.document_id, remote.path)
    with repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT status FROM sync_apply_journal")
        journal = cursor.fetchone()

    assert [action.kind for action in plan.actions] == ["publish_markdown"]
    assert state["markdown"] == "remote edit\n"
    assert state["remote_body"] == "concurrent remote\n"
    assert state["baseline_hash"] == _hash("base")
    assert state["changes"] == 0
    assert state["conflicts"] == 0
    assert state["audits"] == 0
    assert journal["status"] == "mysql_commit_failed"


def test_index_baseline_search_read_and_inbox_boundary(mysql_repo):
    repository, vault = mysql_repo
    (vault / "wiki").mkdir()
    page = vault / "wiki/page.md"
    page.write_text("matrix base\n", encoding="utf-8")
    from obsidian_mysql_mcp.service import KnowledgeService

    service = KnowledgeService(repository, str(vault))
    service._schema_ready = True
    scan = service.reindex(full=True)
    baseline = repository.get_baseline(document_id_for_path("wiki/page.md"))

    assert scan.created == 1
    assert baseline is not None
    assert baseline.base_hash == _hash("matrix base\n")
    assert service.search("matrix")[0]["path"] == "wiki/page.md"
    assert service.read("wiki/page.md")["body"] == "matrix base\n"

    appended = service.append_inbox("capture.md", "matrix inbox", title="Capture")
    assert appended["path"] == "inbox/capture.md"
    assert (vault / "inbox/capture.md").is_file()
    assert not (vault / "wiki/capture.md").exists()
    with pytest.raises(ValueError, match="unsafe vault path"):
        service.append_inbox("../escape.md", "blocked")

    page.write_text("matrix local edit\n", encoding="utf-8")
    plan = SyncEngine(repository, str(vault)).plan()
    actions = {action.kind for action in plan.actions}
    assert "index_markdown" in actions
