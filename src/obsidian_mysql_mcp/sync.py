from __future__ import annotations

import hashlib
import os
import tempfile
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

from .models import Note, SyncAction, SyncPlan, SyncBaseline, TOMBSTONE_HASH
from .repository import DocumentRepository
from .scanner import (
    normalize_relative_path,
    parse_frontmatter,
    resolve_write_path,
    scan_vault,
    split_frontmatter,
)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _read_hash(path: Path) -> str | None:
    if not path.is_file():
        return None
    return _sha256(path.read_text(encoding="utf-8", errors="replace"))


class SyncEngine:
    """Plan and apply three-way Markdown/MySQL synchronization."""

    def __init__(self, repository: DocumentRepository, vault_path: str):
        self.repository = repository
        self.vault_path = Path(vault_path).resolve()

    @contextmanager
    def _lock(self):
        lock_path = self.vault_path / ".obsidian-mysql-sync.lock"
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        handle = lock_path.open("a+")
        try:
            handle.seek(0)
            try:
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            except ImportError:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            yield
        finally:
            try:
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            except ImportError:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            handle.close()

    def plan(self) -> SyncPlan:
        local = {note.path: note for note in scan_vault(self.vault_path)}
        remote = {note.document_id: note for note in self.repository.all_notes()}
        actions: list[SyncAction] = []
        consumed: set[str] = set()
        for baseline in self.repository.all_baselines():
            if baseline.base_hash == TOMBSTONE_HASH:
                continue
            try:
                base_path = normalize_relative_path(baseline.base_path)
            except ValueError:
                action = SyncAction(
                    "reject_path_traversal", baseline.document_id, baseline.base_hash,
                    None, None, baseline.base_path, baseline.base_path,
                )
            else:
                baseline = SyncBaseline(
                    baseline.document_id, baseline.base_hash, base_path
                )
                action = self._plan_document(
                    baseline, local, remote.get(baseline.document_id), consumed
                )
            if action is not None:
                actions.append(action)
        return SyncPlan(actions)

    def _plan_document(self, baseline, local, remote, consumed):
        current = local.get(baseline.base_path)
        if current is not None:
            consumed.add(current.path)
            return self._plan_same_path(baseline, remote, current)

        candidates = [
            note for note in local.values()
            if note.path not in consumed and note.content_hash == baseline.base_hash
        ]
        if remote is not None and len(candidates) == 1:
            candidate = candidates[0]
            if self._identity_conflicts(candidate, baseline.document_id):
                consumed.add(candidate.path)
                return SyncAction(
                    "conflict_identity", baseline.document_id, baseline.base_hash,
                    candidate.content_hash, remote.content_hash,
                    baseline.base_path, candidate.path,
                )
            return SyncAction(
                "rename", baseline.document_id, baseline.base_hash,
                candidate.content_hash, remote.content_hash,
                baseline.base_path, candidate.path, before_hash=candidate.content_hash,
            )
        if remote is not None and len(candidates) > 1:
            for candidate in candidates:
                consumed.add(candidate.path)
            return SyncAction(
                "conflict_rename_ambiguous", baseline.document_id, baseline.base_hash,
                None, remote.content_hash, baseline.base_path, baseline.base_path,
            )
        if remote is None:
            return SyncAction(
                "tombstone", baseline.document_id, baseline.base_hash,
                None, None, baseline.base_path, baseline.base_path,
            )
        if remote.content_hash != baseline.base_hash:
            return SyncAction(
                "conflict_delete_edit", baseline.document_id, baseline.base_hash,
                None, remote.content_hash, baseline.base_path, baseline.base_path,
            )
        return SyncAction(
            "soft_delete_mysql", baseline.document_id, baseline.base_hash,
            None, remote.content_hash, baseline.base_path, baseline.base_path,
        )

    def _plan_same_path(self, baseline, remote, local_note):
        if self._identity_conflicts(local_note, baseline.document_id):
            return SyncAction(
                "conflict_identity", baseline.document_id, baseline.base_hash,
                local_note.content_hash, remote.content_hash if remote else None,
                local_note.path, local_note.path,
            )
        if remote is None:
            return SyncAction(
                "conflict_remote_delete", baseline.document_id, baseline.base_hash,
                local_note.content_hash, None, baseline.base_path, local_note.path,
                before_hash=local_note.content_hash,
            )
        local_changed = local_note.content_hash != baseline.base_hash
        remote_changed = remote.content_hash != baseline.base_hash
        if not local_changed and not remote_changed:
            kind = "skip"
        elif local_changed and not remote_changed:
            kind = "index_markdown"
        elif not local_changed and remote_changed:
            kind = "publish_markdown"
        elif local_note.content_hash == remote.content_hash:
            kind = "converged"
        else:
            kind = "conflict_divergent_edits"
        return SyncAction(
            kind, baseline.document_id, baseline.base_hash,
            local_note.content_hash, remote.content_hash,
            local_note.path, local_note.path,
            body=remote.body if kind == "publish_markdown" else None,
            before_hash=local_note.content_hash,
        )

    @staticmethod
    def _identity_conflicts(note: Note, document_id: str) -> bool:
        return bool(
            note.declared_document_id
            and note.declared_document_id != document_id
        )

    def apply(self, plan: SyncPlan) -> list[str]:
        result: list[str] = []
        for action in plan.actions:
            self._verify(source_path=action.source_path, target_path=action.target_path)
        self._verify_remotes(plan.actions)
        if self.repository.has_incomplete_journal():
            raise RuntimeError("incomplete sync journal requires manual recovery")
        if all(action.kind == "skip" for action in plan.actions):
            return ["skip"] * len(plan.actions)
        with self._lock():
            if self.repository.has_incomplete_journal():
                raise RuntimeError("incomplete sync journal requires manual recovery")
            self._verify_remotes(plan.actions)
            for action in plan.actions:
                result.append(self._apply_action(action))
        return result

    def _verify(self, *, source_path: str, target_path: str):
        try:
            normalize_relative_path(source_path)
            normalize_relative_path(target_path)
        except ValueError as exc:
            raise ValueError(f"path traversal: {exc}") from exc
        resolve_write_path(self.vault_path, target_path)

    def _verify_remotes(self, actions: list[SyncAction]):
        current = {
            note.document_id: note.content_hash
            for note in self.repository.all_notes()
        }
        for action in actions:
            if action.kind == "reject_path_traversal":
                continue
            if current.get(action.document_id) != action.remote_hash:
                raise ValueError(
                    f"remote changed after planning: {action.document_id}"
                )

    def _apply_action(self, action: SyncAction) -> str:
        repository = self.repository
        if action.kind == "reject_path_traversal":
            raise ValueError("path traversal is not allowed")
        if action.kind == "skip":
            return action.kind
        if action.kind == "conflict_identity":
            repository.add_conflict(
                action.document_id, "identity", action.local_hash,
                action.remote_hash, action.base_hash,
            )
            return action.kind
        if action.kind == "conflict_delete_edit":
            repository.add_conflict(
                action.document_id, "delete_edit", action.local_hash,
                action.remote_hash, action.base_hash,
            )
            return action.kind
        if action.kind == "conflict_rename_ambiguous":
            repository.add_conflict(
                action.document_id, "rename_ambiguous", action.local_hash,
                action.remote_hash, action.base_hash,
            )
            return action.kind
        if action.kind == "conflict_divergent_edits":
            repository.add_conflict(
                action.document_id, action.kind, action.local_hash,
                action.remote_hash, action.base_hash,
            )
            return action.kind
        if action.kind == "conflict_remote_delete":
            local_hash = _read_hash(self.vault_path / action.source_path)
            kind = "delete_edit" if local_hash != action.base_hash else "remote_delete"
            repository.add_conflict(
                action.document_id, kind, local_hash, None, action.base_hash,
            )
            return f"conflict_{kind}"
        if action.kind == "rename":
            if _read_hash(self.vault_path / action.target_path) != action.before_hash:
                raise ValueError(f"source changed after planning: {action.target_path}")
            note = next(
                note for note in scan_vault(self.vault_path)
                if note.path == action.target_path
            )
            stored = replace(note, document_id=action.document_id)
            repository.commit_sync(
                stored, "rename", action.document_id, stored.content_hash,
                action.target_path, expected_hash=action.remote_hash,
                old_path=action.source_path,
            )
            return action.kind
        if action.kind == "index_markdown":
            if _read_hash(self.vault_path / action.target_path) != action.before_hash:
                raise ValueError(f"source changed after planning: {action.target_path}")
            local_note = next(
                note for note in scan_vault(self.vault_path)
                if note.path == action.target_path
            )
            stored = replace(local_note, document_id=action.document_id)
            repository.update_sync_document(
                stored, "update", action.document_id, stored.content_hash,
                action.target_path, expected_hash=action.remote_hash,
            )
            return action.kind
        if action.kind == "publish_markdown":
            return self._publish(action)
        if action.kind == "converged":
            repository.set_baseline(action.document_id, action.local_hash, action.target_path)
            return action.kind
        if action.kind == "soft_delete_mysql":
            if (self.vault_path / action.source_path).exists():
                raise ValueError(f"source changed after planning: {action.source_path}")
            repository.delete_sync_document(
                action.document_id, action.source_path, TOMBSTONE_HASH,
                expected_hash=action.remote_hash, tombstone=False,
            )
            return action.kind
        if action.kind == "tombstone":
            if (self.vault_path / action.source_path).exists():
                raise ValueError(f"source changed after planning: {action.source_path}")
            repository.delete_sync_document(
                action.document_id, action.source_path, TOMBSTONE_HASH,
                expected_hash=action.remote_hash, tombstone=True,
            )
            return action.kind
        raise ValueError(f"unknown sync action: {action.kind}")

    def _publish(self, action: SyncAction) -> str:
        target = resolve_write_path(self.vault_path, action.target_path)
        body = action.body or ""
        if _read_hash(target) != action.before_hash:
            raise ValueError(f"source changed after planning: {action.target_path}")
        prefix, _ = split_frontmatter(target.read_text(encoding="utf-8", errors="replace"))
        if prefix and not prefix.endswith(("\n", "\r")):
            prefix += "\n"
        content = prefix + body
        replacement_hash = _sha256(content)
        target.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(prefix=".sync-", dir=target.parent)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            if _read_hash(target) != action.before_hash:
                raise ValueError(f"source changed after planning: {action.target_path}")
            journal_id = self.repository.add_journal(
                action.target_path, action.before_hash, replacement_hash,
                "markdown_replaced",
            )
            os.replace(temporary, target)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        frontmatter, _ = parse_frontmatter(content)
        note = Note(
            document_id=action.document_id,
            path=action.target_path,
            title=str(frontmatter.get("title") or Path(action.target_path).stem),
            body=body,
            content_hash=replacement_hash,
            revision=0,
            size_bytes=len(content.encode("utf-8")),
            modified_ns=target.stat().st_mtime_ns,
        )
        try:
            self.repository.commit_sync(
                note, "update", action.document_id, note.content_hash,
                action.target_path, expected_hash=action.remote_hash,
                audit=True, journal_id=journal_id,
            )
        except Exception:
            if self.repository.get_journal(journal_id)["status"] != "complete":
                self.repository.add_journal(
                    action.target_path, action.before_hash, note.content_hash,
                    "mysql_commit_failed", journal_id,
                )
            raise
        return action.kind
