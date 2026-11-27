from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path

import pymysql
from pymysql.cursors import DictCursor

from .models import Change, Note, SyncBaseline


class DocumentRepository:
    """Storage contract shared by the indexer and the MCP server."""

    def find_by_id(self, document_id: str):
        raise NotImplementedError

    def find_by_path(self, source_uri: str):
        raise NotImplementedError

    def all_notes(self) -> list[Note]:
        raise NotImplementedError

    def apply_index_batch(self, writes, deletes):
        for note, change_type, old_path in writes:
            if change_type != "baseline":
                self.upsert(note, change_type, old_path)
        for note in deletes:
            self.mark_deleted(note.document_id, note.path)
        for note, _, _ in writes:
            self.set_baseline(note.document_id, note.content_hash, note.path)
        for note in deletes:
            self.set_baseline(note.document_id, "0" * 64, note.path)

    def upsert(self, note: Note, change_type: str, old_path: str | None = None):
        raise NotImplementedError

    def mark_deleted(self, document_id: str, source_uri: str):
        raise NotImplementedError

    def search(self, query: str, limit: int = 10) -> list[dict]:
        raise NotImplementedError

    def status(self) -> dict:
        raise NotImplementedError

    def record_write(self, note: Note, target_path: str, writer_owner: str):
        raise NotImplementedError

    def record_tombstone(self, document_id: str, source_uri: str, content_hash: str):
        raise NotImplementedError

    def clear_deleted(self, document_id: str):
        raise NotImplementedError

    def set_baseline(self, document_id: str, base_hash: str, base_path: str):
        raise NotImplementedError

    def get_baseline(self, document_id: str):
        raise NotImplementedError

    def all_baselines(self) -> list[SyncBaseline]:
        raise NotImplementedError

    def get_journal(self, journal_id: int) -> dict:
        raise NotImplementedError

    def has_incomplete_journal(self) -> bool:
        raise NotImplementedError

    def add_conflict(self, *args, **kwargs):
        raise NotImplementedError

    def unresolved_conflicts(self) -> list[dict]:
        raise NotImplementedError

    def add_journal(self, *args, **kwargs):
        raise NotImplementedError

    def complete_journal(self, journal_id: int):
        raise NotImplementedError

    def commit_sync(
        self,
        note: Note | None,
        change_type: str,
        document_id: str,
        base_hash: str,
        base_path: str,
        *,
        expected_hash: str | None,
        old_path: str | None = None,
        audit: bool = False,
        journal_id: int | None = None,
    ):
        raise NotImplementedError

    def update_sync_document(
        self,
        note: Note,
        change_type: str,
        document_id: str,
        base_hash: str,
        base_path: str,
        *,
        expected_hash: str | None,
        old_path: str | None = None,
        audit: bool = False,
    ):
        raise NotImplementedError

    def delete_sync_document(
        self,
        document_id: str,
        source_uri: str,
        base_hash: str,
        *,
        expected_hash: str | None,
        tombstone: bool,
    ):
        raise NotImplementedError


class MemoryRepository(DocumentRepository):
    """Fast reference implementation used by tests and dry runs."""

    def __init__(self):
        self.notes: dict[str, Note] = {}
        self.changes: list[Change] = []
        self.audits: list[dict] = []
        self.baselines: dict[str, SyncBaseline] = {}
        self.conflicts: list[dict] = []
        self.journal: list[dict] = []
        self.last_scan = None

    def find_by_id(self, document_id: str):
        return self.notes.get(document_id)

    def find_by_path(self, source_uri: str):
        return next((note for note in self.notes.values() if note.path == source_uri), None)

    def all_notes(self) -> list[Note]:
        return list(self.notes.values())

    def upsert(self, note: Note, change_type: str, old_path: str | None = None):
        previous = self.find_by_id(note.document_id)
        revision = (previous.revision if previous else 0) + 1
        stored = Note(
            document_id=note.document_id,
            path=note.path,
            title=note.title,
            body=note.body,
            content_hash=note.content_hash,
            revision=revision,
            size_bytes=note.size_bytes,
            modified_ns=note.modified_ns,
            writer_owner=note.writer_owner,
            source_type=note.source_type,
        )
        self.notes[stored.document_id] = stored
        self.changes.append(
            Change.now(
                stored.document_id,
                change_type,
                old_path,
                stored.path,
                stored.content_hash,
            )
        )
        return stored

    def mark_deleted(self, document_id: str, source_uri: str):
        note = self.notes.pop(document_id, None)
        if note is not None:
            self.changes.append(
                Change.now(document_id, "delete", source_uri, None, note.content_hash)
            )
        return note is not None

    def record_tombstone(self, document_id: str, source_uri: str, content_hash: str):
        if not any(
            change.document_id == document_id
            and change.change_type == "delete"
            and change.old_path == source_uri
            for change in self.changes
        ):
            self.changes.append(
                Change.now(document_id, "delete", source_uri, None, content_hash)
            )

    def clear_deleted(self, document_id: str):
        # Memory notes are removed on delete; restoring the note happens in upsert.
        return None

    def search(self, query: str, limit: int = 10) -> list[dict]:
        needle = query.casefold().strip()
        if not needle:
            return []
        hits = []
        for note in self.notes.values():
            haystack = f"{note.title}\n{note.path}\n{note.body}".casefold()
            if needle in haystack:
                hits.append(
                    {
                        "document_id": note.document_id,
                        "path": note.path,
                        "title": note.title,
                        "excerpt": _excerpt(note.body, needle),
                    }
                )
        return hits[: max(1, min(limit, 50))]

    def get_meta(self, key: str, default=None):
        return (getattr(self, "meta", {}) or {}).get(key, default)

    def set_meta(self, key: str, value: str):
        if not hasattr(self, "meta"):
            self.meta = {}
        self.meta[key] = value

    def status(self) -> dict:
        return {
            "documents": len(self.notes),
            "changes": len(self.changes),
            "last_scan": self.last_scan,
            "backend": "memory",
        }

    def record_write(self, note: Note, target_path: str, writer_owner: str):
        self.audits.append(
            {
                "document_id": note.document_id,
                "target_path": target_path,
                "writer_owner": writer_owner,
                "content_hash": note.content_hash,
            }
        )

    def set_baseline(self, document_id: str, base_hash: str, base_path: str):
        self.baselines[document_id] = SyncBaseline(document_id, base_hash, base_path)

    def get_baseline(self, document_id: str) -> SyncBaseline | None:
        return self.baselines.get(document_id)

    def all_baselines(self) -> list[SyncBaseline]:
        return list(self.baselines.values())

    def get_journal(self, journal_id: int) -> dict:
        return next(row for row in self.journal if row["id"] == journal_id)

    def has_incomplete_journal(self) -> bool:
        return any(row["status"] != "complete" for row in self.journal)

    def add_conflict(
        self,
        document_id: str,
        kind: str,
        local_hash: str | None,
        remote_hash: str | None,
        base_hash: str,
    ) -> int:
        for row in self.conflicts:
            if (
                row["document_id"] == document_id
                and row["kind"] == kind
                and row["resolved_at"] is None
            ):
                return row["id"]
        conflict_id = len(self.conflicts) + 1
        self.conflicts.append(
            {
                "id": conflict_id,
                "document_id": document_id,
                "kind": kind,
                "local_hash": local_hash,
                "remote_hash": remote_hash,
                "base_hash": base_hash,
                "resolved_at": None,
            }
        )
        return conflict_id

    def unresolved_conflicts(self) -> list[dict]:
        return [row for row in self.conflicts if row["resolved_at"] is None]

    def add_journal(
        self,
        target_path: str,
        expected_before_hash: str,
        replacement_hash: str,
        status: str,
        conflict_id: int | None = None,
    ) -> int:
        if status == "mysql_commit_failed" and conflict_id is not None:
            for row in self.journal:
                if row["id"] == conflict_id:
                    row["status"] = status
                    return conflict_id
        journal_id = len(self.journal) + 1
        self.journal.append(
            {
                "id": journal_id,
                "conflict_id": conflict_id,
                "target_path": target_path,
                "expected_before_hash": expected_before_hash,
                "replacement_hash": replacement_hash,
                "status": status,
            }
        )
        return journal_id

    def commit_sync(
        self,
        note: Note | None,
        change_type: str,
        document_id: str,
        base_hash: str,
        base_path: str,
        *,
        expected_hash: str | None,
        old_path: str | None = None,
        audit: bool = False,
        journal_id: int | None = None,
    ):
        self._assert_expected_remote(document_id, expected_hash)
        if note is not None:
            self.upsert(note, change_type, old_path)
        self.set_baseline(document_id, base_hash, base_path)
        if audit and note is not None:
            self.record_write(note, note.path, "sync")
        if journal_id is not None:
            self.complete_journal(journal_id)

    def complete_journal(self, journal_id: int):
        for row in self.journal:
            if row["id"] == journal_id:
                row["status"] = "complete"
                return

    def update_sync_document(
        self,
        note: Note,
        change_type: str,
        document_id: str,
        base_hash: str,
        base_path: str,
        *,
        expected_hash: str | None,
        old_path: str | None = None,
        audit: bool = False,
    ):
        self._assert_expected_remote(document_id, expected_hash)
        self.upsert(note, change_type, old_path)
        self.set_baseline(document_id, base_hash, base_path)
        if audit:
            self.record_write(note, note.path, "sync")

    def delete_sync_document(
        self,
        document_id: str,
        source_uri: str,
        base_hash: str,
        *,
        expected_hash: str | None,
        tombstone: bool,
    ):
        self._assert_expected_remote(document_id, expected_hash)
        if not tombstone:
            if self.find_by_id(document_id) is not None:
                self.mark_deleted(document_id, source_uri)
            self.set_baseline(document_id, base_hash, source_uri)
            return
        self.mark_deleted(document_id, source_uri)
        self.record_tombstone(document_id, source_uri, base_hash)
        self.set_baseline(document_id, base_hash, source_uri)

    def _assert_expected_remote(
        self, document_id: str, expected_hash: str | None
    ):
        current = self.find_by_id(document_id)
        current_hash = current.content_hash if current else None
        if current_hash != expected_hash:
            raise ValueError(f"remote changed during sync commit: {document_id}")


def _excerpt(text: str, query: str, radius: int = 100) -> str:
    at = text.casefold().find(query)
    if at < 0:
        return text[: radius * 2].replace("\n", " ").strip()
    start = max(0, at - radius)
    end = min(len(text), at + len(query) + radius)
    return ("..." if start else "") + text[start:end].replace("\n", " ").strip() + (
        "..." if end < len(text) else ""
    )


class MySQLRepository(DocumentRepository):
    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 3306,
        user: str,
        password: str,
        database: str = "obsidian_mysql_mcp",
        unix_socket: str | None = None,
    ):
        self.connection_options = {
            "host": host,
            "port": port,
            "user": user,
            "password": password,
            "database": database,
            "charset": "utf8mb4",
            "autocommit": False,
            "cursorclass": DictCursor,
            "unix_socket": unix_socket,
        }
        self.last_scan = None

    @contextmanager
    def connect(self):
        connection = pymysql.connect(**self.connection_options)
        try:
            yield connection
        finally:
            connection.close()

    def ensure_schema(self):
        schema = (Path(__file__).with_name("schema.sql")).read_text(encoding="utf-8")
        with self.connect() as connection:
            with connection.cursor() as cursor:
                for statement in schema.split(";"):
                    statement = statement.strip()
                    if statement:
                        cursor.execute(statement)
            connection.commit()
            self.set_meta("last_scan", self.get_meta("last_scan") or "")

    def ensure_database(self):
        if not self.connection_options["password"]:
            raise ValueError(
                "MySQL password is empty; run "
                "`python -m obsidian_mysql_mcp password set` or set "
                "OBSIDIAN_MYSQL_PASSWORD"
            )
        if not self.connection_options["database"].replace("_", "").isalnum():
            raise ValueError("database name may only contain letters, digits and underscores")
        options = dict(self.connection_options)
        options.pop("database")
        database = self.connection_options["database"]
        connection = pymysql.connect(**options)
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"CREATE DATABASE IF NOT EXISTS `{database}` "
                    "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
                )
            connection.commit()
        finally:
            connection.close()

    def find_by_id(self, document_id: str):
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT * FROM documents WHERE document_id=%s AND deleted_at IS NULL",
                (document_id,),
            )
            row = cursor.fetchone()
        return _row_to_note(row) if row else None

    def find_by_path(self, source_uri: str):
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT * FROM documents "
                "WHERE source_type='obsidian' AND source_uri=%s "
                "AND deleted_at IS NULL",
                (source_uri,),
            )
            row = cursor.fetchone()
        return _row_to_note(row) if row else None

    def all_notes(self) -> list[Note]:
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute("SELECT * FROM documents WHERE deleted_at IS NULL")
            rows = cursor.fetchall()
        return [_row_to_note(row) for row in rows]

    def apply_index_batch(self, writes, deletes):
        if not writes and not deletes:
            return
        with self.connect() as connection, connection.cursor() as cursor:
            try:
                for note, change_type, old_path in writes:
                    if change_type != "baseline":
                        self._upsert_with_cursor(cursor, note, change_type, old_path)
                    self._set_baseline_with_cursor(
                        cursor, note.document_id, note.content_hash, note.path
                    )
                for note in deletes:
                    cursor.execute(
                        "UPDATE documents SET deleted_at=UTC_TIMESTAMP(6), "
                        "updated_at=UTC_TIMESTAMP(6) "
                        "WHERE document_id=%s AND deleted_at IS NULL",
                        (note.document_id,),
                    )
                    if cursor.rowcount:
                        cursor.execute(
                            "INSERT INTO sync_changes "
                            "(document_id, change_type, old_path, new_path, "
                            "content_hash, created_at) "
                            "VALUES (%s, 'delete', %s, NULL, %s, UTC_TIMESTAMP(6))",
                            (note.document_id, note.path, note.content_hash),
                        )
                    self._set_baseline_with_cursor(
                        cursor, note.document_id, "0" * 64, note.path
                    )
                connection.commit()
            except Exception:
                connection.rollback()
                raise

    @staticmethod
    def _set_baseline_with_cursor(cursor, document_id, base_hash, base_path):
        cursor.execute(
            "INSERT INTO sync_baselines "
            "(document_id, base_hash, base_path, updated_at) "
            "VALUES (%s, %s, %s, UTC_TIMESTAMP(6)) "
            "ON DUPLICATE KEY UPDATE base_hash=VALUES(base_hash), "
            "base_path=VALUES(base_path), updated_at=UTC_TIMESTAMP(6)",
            (document_id, base_hash, base_path),
        )

    def upsert(self, note: Note, change_type: str, old_path: str | None = None):
        if len(note.path) > 700:
            raise ValueError("vault path exceeds the 700-character MySQL limit")
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO documents (
                  document_id, source_type, source_uri, title, body, content_hash,
                  revision, writer_owner, size_bytes, modified_ns, created_at,
                  updated_at, deleted_at
                ) VALUES (
                  %s, %s, %s, %s, %s, %s, 1, %s, %s, %s, UTC_TIMESTAMP(6),
                  UTC_TIMESTAMP(6), NULL
                )
                ON DUPLICATE KEY UPDATE
                  source_uri=VALUES(source_uri),
                  title=VALUES(title),
                  body=VALUES(body),
                  content_hash=VALUES(content_hash),
                  revision=revision + 1,
                  writer_owner=VALUES(writer_owner),
                  size_bytes=VALUES(size_bytes),
                  modified_ns=VALUES(modified_ns),
                  updated_at=UTC_TIMESTAMP(6),
                  deleted_at=NULL
                """,
                (
                    note.document_id,
                    note.source_type,
                    note.path,
                    note.title,
                    note.body,
                    note.content_hash,
                    note.writer_owner,
                    note.size_bytes,
                    note.modified_ns,
                ),
            )
            cursor.execute(
                """
                INSERT INTO sync_changes (
                  document_id, change_type, old_path, new_path,
                  content_hash, created_at
                ) VALUES (%s, %s, %s, %s, %s, UTC_TIMESTAMP(6))
                """,
                (note.document_id, change_type, old_path, note.path, note.content_hash),
            )
            connection.commit()
        return self.find_by_id(note.document_id)

    def mark_deleted(self, document_id: str, source_uri: str):
        if len(source_uri) > 700:
            source_uri = source_uri[:700]
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                "UPDATE documents SET deleted_at=UTC_TIMESTAMP(6), "
                "updated_at=UTC_TIMESTAMP(6) "
                "WHERE document_id=%s AND deleted_at IS NULL",
                (document_id,),
            )
            if cursor.rowcount:
                cursor.execute(
                    "INSERT INTO sync_changes "
                    "(document_id, change_type, old_path, new_path, content_hash, created_at) "
                    "SELECT document_id, 'delete', source_uri, NULL, content_hash, "
                    "UTC_TIMESTAMP(6) FROM documents WHERE document_id=%s",
                    (document_id,),
                )
            connection.commit()
        return bool(cursor.rowcount)

    def record_tombstone(self, document_id: str, source_uri: str, content_hash: str):
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT 1 FROM sync_changes WHERE document_id=%s "
                "AND change_type='delete' AND old_path=%s LIMIT 1",
                (document_id, source_uri),
            )
            if cursor.fetchone() is None:
                cursor.execute(
                    "INSERT INTO sync_changes "
                    "(document_id, change_type, old_path, new_path, content_hash, created_at) "
                    "VALUES (%s, 'delete', %s, NULL, %s, UTC_TIMESTAMP(6))",
                    (document_id, source_uri, content_hash),
                )
            connection.commit()

    def clear_deleted(self, document_id: str):
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                "UPDATE documents SET deleted_at=NULL, updated_at=UTC_TIMESTAMP(6) "
                "WHERE document_id=%s",
                (document_id,),
            )
            connection.commit()

    def search(self, query: str, limit: int = 10) -> list[dict]:
        limit = max(1, min(limit, 50))
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT document_id, source_uri AS path, title,
                  SUBSTRING(body, 1, 500) AS excerpt
                FROM documents
                WHERE deleted_at IS NULL
                  AND (title LIKE %s OR body LIKE %s OR source_uri LIKE %s)
                ORDER BY updated_at DESC
                LIMIT %s
                """,
                (f"%{query}%", f"%{query}%", f"%{query}%", limit),
            )
            return list(cursor.fetchall())

    def status(self) -> dict:
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT COUNT(*) AS documents FROM documents WHERE deleted_at IS NULL"
            )
            documents = cursor.fetchone()["documents"]
            cursor.execute("SELECT COUNT(*) AS changes FROM sync_changes")
            changes = cursor.fetchone()["changes"]
            last_scan = self.get_meta("last_scan")
        return {
            "documents": documents,
            "changes": changes,
            "last_scan": last_scan or None,
            "backend": "mysql",
        }

    def get_meta(self, key: str, default=None):
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute("SELECT meta_value FROM app_meta WHERE meta_key=%s", (key,))
            row = cursor.fetchone()
        return row["meta_value"] if row else default

    def set_meta(self, key: str, value: str):
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO app_meta (meta_key, meta_value, updated_at) "
                "VALUES (%s, %s, UTC_TIMESTAMP(6)) "
                "ON DUPLICATE KEY UPDATE "
                "meta_value=VALUES(meta_value), updated_at=UTC_TIMESTAMP(6)",
                (key, value),
            )
            connection.commit()

    def record_write(self, note: Note, target_path: str, writer_owner: str):
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO write_audit (
                  document_id, target_path, writer_owner, content_hash, created_at
                ) VALUES (%s, %s, %s, %s, UTC_TIMESTAMP(6))
                """,
                (note.document_id, target_path, writer_owner, note.content_hash),
            )
            connection.commit()

    def set_baseline(self, document_id: str, base_hash: str, base_path: str):
        with self.connect() as connection, connection.cursor() as cursor:
            self._set_baseline_with_cursor(
                cursor, document_id, base_hash, base_path
            )
            if base_hash == "0" * 64:
                cursor.execute(
                    "UPDATE documents SET deleted_at=COALESCE(deleted_at, UTC_TIMESTAMP(6)), "
                    "updated_at=UTC_TIMESTAMP(6) WHERE document_id=%s",
                    (document_id,),
                )
            connection.commit()

    def get_baseline(self, document_id: str) -> SyncBaseline | None:
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT document_id, base_hash, base_path "
                "FROM sync_baselines WHERE document_id=%s",
                (document_id,),
            )
            row = cursor.fetchone()
        return SyncBaseline(**row) if row else None

    def all_baselines(self) -> list[SyncBaseline]:
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT document_id, base_hash, base_path "
                "FROM sync_baselines ORDER BY document_id"
            )
            return [SyncBaseline(**row) for row in cursor.fetchall()]

    def get_journal(self, journal_id: int) -> dict:
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT id, target_path, expected_before_hash, replacement_hash, "
                "status FROM sync_apply_journal WHERE id=%s",
                (journal_id,),
            )
            row = cursor.fetchone()
        if row is None:
            raise KeyError(journal_id)
        return row

    def has_incomplete_journal(self) -> bool:
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT 1 FROM sync_apply_journal "
                "WHERE status<>'complete' LIMIT 1"
            )
            return cursor.fetchone() is not None

    def add_conflict(
        self,
        document_id: str,
        kind: str,
        local_hash: str | None,
        remote_hash: str | None,
        base_hash: str,
    ) -> int:
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT id FROM sync_conflicts WHERE document_id=%s "
                "AND kind=%s AND resolved_at IS NULL LIMIT 1",
                (document_id, kind),
            )
            existing = cursor.fetchone()
            if existing:
                return int(existing["id"])
            cursor.execute(
                "INSERT INTO sync_conflicts "
                "(document_id, kind, local_hash, remote_hash, base_hash, created_at) "
                "VALUES (%s, %s, %s, %s, %s, UTC_TIMESTAMP(6))",
                (document_id, kind, local_hash, remote_hash, base_hash),
            )
            conflict_id = cursor.lastrowid
            connection.commit()
        return int(conflict_id)

    def unresolved_conflicts(self) -> list[dict]:
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT * FROM sync_conflicts WHERE resolved_at IS NULL ORDER BY id"
            )
            return list(cursor.fetchall())

    def add_journal(
        self,
        target_path: str,
        expected_before_hash: str,
        replacement_hash: str,
        status: str,
        conflict_id: int | None = None,
    ) -> int:
        with self.connect() as connection, connection.cursor() as cursor:
            if status == "mysql_commit_failed" and conflict_id is not None:
                cursor.execute(
                    "UPDATE sync_apply_journal SET status=%s, completed_at=UTC_TIMESTAMP(6) "
                    "WHERE id=%s",
                    (status, conflict_id),
                )
                connection.commit()
                return conflict_id
            cursor.execute(
                "INSERT INTO sync_apply_journal "
                "(conflict_id, target_path, expected_before_hash, replacement_hash, status, created_at) "
                "VALUES (%s, %s, %s, %s, %s, UTC_TIMESTAMP(6))",
                (
                    conflict_id, target_path, expected_before_hash,
                    replacement_hash, status,
                ),
            )
            journal_id = cursor.lastrowid
            connection.commit()
        return int(journal_id)

    def complete_journal(self, journal_id: int):
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                "UPDATE sync_apply_journal SET status='complete', "
                "completed_at=UTC_TIMESTAMP(6) WHERE id=%s",
                (journal_id,),
            )
            connection.commit()

    def commit_sync(
        self,
        note: Note | None,
        change_type: str,
        document_id: str,
        base_hash: str,
        base_path: str,
        *,
        expected_hash: str | None,
        old_path: str | None = None,
        audit: bool = False,
        journal_id: int | None = None,
    ):
        with self.connect() as connection, connection.cursor() as cursor:
            try:
                self._assert_expected_remote_with_cursor(
                    cursor, document_id, expected_hash
                )
                if note is not None:
                    self._upsert_with_cursor(cursor, note, change_type, old_path)
                cursor.execute(
                    "INSERT INTO sync_baselines "
                    "(document_id, base_hash, base_path, updated_at) "
                    "VALUES (%s, %s, %s, UTC_TIMESTAMP(6)) "
                    "ON DUPLICATE KEY UPDATE base_hash=VALUES(base_hash), "
                    "base_path=VALUES(base_path), updated_at=UTC_TIMESTAMP(6)",
                    (document_id, base_hash, base_path),
                )
                if base_hash == "0" * 64:
                    cursor.execute(
                        "UPDATE documents SET deleted_at="
                        "COALESCE(deleted_at, UTC_TIMESTAMP(6)), "
                        "updated_at=UTC_TIMESTAMP(6) WHERE document_id=%s",
                        (document_id,),
                    )
                if audit and note is not None:
                    cursor.execute(
                        "INSERT INTO write_audit "
                        "(document_id, target_path, writer_owner, content_hash, created_at) "
                        "VALUES (%s, %s, 'sync', %s, UTC_TIMESTAMP(6))",
                        (note.document_id, note.path, note.content_hash),
                    )
                if journal_id is not None:
                    cursor.execute(
                        "UPDATE sync_apply_journal SET status='complete', "
                        "completed_at=UTC_TIMESTAMP(6) WHERE id=%s",
                        (journal_id,),
                    )
                connection.commit()
            except Exception:
                connection.rollback()
                raise

    def update_sync_document(
        self,
        note: Note,
        change_type: str,
        document_id: str,
        base_hash: str,
        base_path: str,
        *,
        expected_hash: str | None,
        old_path: str | None = None,
        audit: bool = False,
    ):
        with self.connect() as connection, connection.cursor() as cursor:
            try:
                self._assert_expected_remote_with_cursor(
                    cursor, document_id, expected_hash
                )
                self._upsert_with_cursor(cursor, note, change_type, old_path)
                cursor.execute(
                    "INSERT INTO sync_baselines "
                    "(document_id, base_hash, base_path, updated_at) "
                    "VALUES (%s, %s, %s, UTC_TIMESTAMP(6)) "
                    "ON DUPLICATE KEY UPDATE base_hash=VALUES(base_hash), "
                    "base_path=VALUES(base_path), updated_at=UTC_TIMESTAMP(6)",
                    (document_id, base_hash, base_path),
                )
                if audit:
                    cursor.execute(
                        "INSERT INTO write_audit "
                        "(document_id, target_path, writer_owner, content_hash, created_at) "
                        "VALUES (%s, %s, 'sync', %s, UTC_TIMESTAMP(6))",
                        (note.document_id, note.path, note.content_hash),
                    )
                connection.commit()
            except Exception:
                connection.rollback()
                raise

    def delete_sync_document(
        self,
        document_id: str,
        source_uri: str,
        base_hash: str,
        *,
        expected_hash: str | None,
        tombstone: bool,
    ):
        with self.connect() as connection, connection.cursor() as cursor:
            try:
                self._assert_expected_remote_with_cursor(
                    cursor, document_id, expected_hash
                )
                cursor.execute(
                    "UPDATE documents SET deleted_at="
                    "COALESCE(deleted_at, UTC_TIMESTAMP(6)), updated_at=UTC_TIMESTAMP(6) "
                    "WHERE document_id=%s",
                    (document_id,),
                )
                cursor.execute(
                    "INSERT INTO sync_baselines "
                    "(document_id, base_hash, base_path, updated_at) "
                    "VALUES (%s, %s, %s, UTC_TIMESTAMP(6)) "
                    "ON DUPLICATE KEY UPDATE base_hash=VALUES(base_hash), "
                    "base_path=VALUES(base_path), updated_at=UTC_TIMESTAMP(6)",
                    (document_id, base_hash, source_uri),
                )
                cursor.execute(
                    "SELECT 1 FROM sync_changes WHERE document_id=%s "
                    "AND change_type='delete' AND old_path=%s LIMIT 1",
                    (document_id, source_uri),
                )
                if cursor.fetchone() is None:
                    cursor.execute(
                        "INSERT INTO sync_changes "
                        "(document_id, change_type, old_path, new_path, content_hash, created_at) "
                        "VALUES (%s, 'delete', %s, NULL, %s, UTC_TIMESTAMP(6))",
                        (document_id, source_uri, base_hash),
                    )
                connection.commit()
            except Exception:
                connection.rollback()
                raise

    @staticmethod
    def _assert_expected_remote_with_cursor(
        cursor, document_id: str, expected_hash: str | None
    ):
        cursor.execute(
            "SELECT content_hash FROM documents "
            "WHERE document_id=%s AND deleted_at IS NULL FOR UPDATE",
            (document_id,),
        )
        row = cursor.fetchone()
        current_hash = row["content_hash"] if row else None
        if current_hash != expected_hash:
            raise ValueError(f"remote changed during sync commit: {document_id}")

    @staticmethod
    def _upsert_with_cursor(cursor, note: Note, change_type: str, old_path):
        if len(note.path) > 700:
            raise ValueError("vault path exceeds the 700-character MySQL limit")
        cursor.execute(
            """
            INSERT INTO documents (
              document_id, source_type, source_uri, title, body, content_hash,
              revision, writer_owner, size_bytes, modified_ns, created_at,
              updated_at, deleted_at
            ) VALUES (
              %s, %s, %s, %s, %s, %s, 1, %s, %s, %s, UTC_TIMESTAMP(6),
              UTC_TIMESTAMP(6), NULL
            )
            ON DUPLICATE KEY UPDATE
              source_uri=VALUES(source_uri), title=VALUES(title),
              body=VALUES(body), content_hash=VALUES(content_hash),
              revision=revision + 1, writer_owner=VALUES(writer_owner),
              size_bytes=VALUES(size_bytes), modified_ns=VALUES(modified_ns),
              updated_at=UTC_TIMESTAMP(6), deleted_at=NULL
            """,
            (
                note.document_id, note.source_type, note.path, note.title,
                note.body, note.content_hash, note.writer_owner,
                note.size_bytes, note.modified_ns,
            ),
        )
        cursor.execute(
            "INSERT INTO sync_changes "
            "(document_id, change_type, old_path, new_path, content_hash, created_at) "
            "VALUES (%s, %s, %s, %s, %s, UTC_TIMESTAMP(6))",
            (note.document_id, change_type, old_path, note.path, note.content_hash),
        )


def _row_to_note(row: dict) -> Note:
    return Note(
        document_id=row["document_id"],
        path=row["source_uri"],
        title=row["title"],
        body=row["body"],
        content_hash=row["content_hash"],
        revision=int(row["revision"]),
        size_bytes=int(row["size_bytes"]),
        modified_ns=int(row["modified_ns"]),
        writer_owner=row["writer_owner"],
        source_type=row["source_type"],
    )
