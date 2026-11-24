from __future__ import annotations

import hashlib
from pathlib import Path

from .indexer import Indexer
from .models import Note, ScanResult
from .repository import DocumentRepository, MySQLRepository
from .scanner import document_id_for_path, normalize_relative_path, resolve_write_path


class KnowledgeService:
    def __init__(self, repository: DocumentRepository, vault_path: str):
        self.repository = repository
        self.vault_path = Path(vault_path).resolve()
        self.indexer = Indexer(repository, str(self.vault_path))
        self._schema_ready = False

    @classmethod
    def from_config(cls, config) -> "KnowledgeService":
        repository = MySQLRepository(
            host=config.mysql_host,
            port=config.mysql_port,
            user=config.mysql_user,
            password=config.mysql_password,
            database=config.mysql_database,
        )
        return cls(repository, config.vault_path)

    def reindex(self, *, full: bool = False) -> ScanResult:
        self._ensure_mysql()
        return self.indexer.scan(full=full)

    def search(self, query: str, limit: int = 10) -> list[dict]:
        if not query.strip():
            return []
        self._ensure_mysql()
        return self.repository.search(query, limit)

    def read(self, path: str, *, max_chars: int = 20000) -> dict:
        self._ensure_mysql()
        rel = normalize_relative_path(path)
        note = self.repository.find_by_path(rel)
        if note is None:
            return {"found": False, "path": rel}
        return {
            "found": True,
            "document_id": note.document_id,
            "path": note.path,
            "title": note.title,
            "body": note.body[: max(1, min(max_chars, 100000))],
            "content_hash": note.content_hash,
            "revision": note.revision,
        }

    def status(self) -> dict:
        self._ensure_mysql()
        return {
            "vault_path": str(self.vault_path),
            **self.repository.status(),
        }

    def append_inbox(self, filename: str, content: str, *, title: str | None = None) -> dict:
        if len(content) > 100000:
            raise ValueError("content exceeds 100000 characters")
        safe_name = normalize_relative_path(filename)
        if not safe_name.lower().endswith(".md"):
            safe_name += ".md"
        rel = f"inbox/{safe_name}"
        target = resolve_write_path(self.vault_path, rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        prefix = f"# {title.strip()}\n\n" if title and title.strip() else ""
        record = prefix + content.strip() + "\n"
        if target.exists():
            with target.open("a", encoding="utf-8") as handle:
                handle.write("\n" + record)
        else:
            target.write_text(record, encoding="utf-8")
        self._ensure_mysql()
        existing = self.repository.find_by_path(rel)
        raw = target.read_text(encoding="utf-8")
        note = Note(
            document_id=existing.document_id if existing else document_id_for_path(rel),
            path=rel,
            title=title.strip() if title and title.strip() else target.stem,
            body=raw,
            content_hash=hashlib.sha256(raw.encode("utf-8")).hexdigest(),
            revision=0,
            size_bytes=len(raw.encode("utf-8")),
            modified_ns=target.stat().st_mtime_ns,
            writer_owner="mcp",
        )
        self.repository.upsert(note, "create" if existing is None else "update")
        self.repository.record_write(note, rel, "mcp")
        return {"path": rel, "document_id": note.document_id}

    def _ensure_mysql(self) -> None:
        if isinstance(self.repository, MySQLRepository) and not self._schema_ready:
            self.repository.ensure_database()
            self.repository.ensure_schema()
            self._schema_ready = True
