from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path

import pymysql
from pymysql.cursors import DictCursor

from .models import Change, Note, ScanResult


class DocumentRepository:
    """Storage contract shared by the indexer and the MCP server."""

    def find_by_id(self, document_id: str):
        raise NotImplementedError

    def find_by_path(self, source_uri: str):
        raise NotImplementedError

    def all_notes(self) -> list[Note]:
        raise NotImplementedError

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


class MemoryRepository(DocumentRepository):
    """Fast reference implementation used by tests and dry runs."""

    def __init__(self):
        self.notes: dict[str, Note] = {}
        self.changes: list[Change] = []
        self.audits: list[dict] = []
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
                "MySQL password is empty; set OBSIDIAN_MYSQL_PASSWORD "
                "or enter it in the GUI"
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
