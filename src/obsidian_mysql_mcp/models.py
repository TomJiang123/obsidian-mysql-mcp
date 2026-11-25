from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone


TOMBSTONE_HASH = "0" * 64


@dataclass(frozen=True)
class Note:
    document_id: str
    path: str
    title: str
    body: str
    content_hash: str
    revision: int
    size_bytes: int
    modified_ns: int
    writer_owner: str = "obsidian"
    source_type: str = "obsidian"
    declared_document_id: str | None = None


@dataclass(frozen=True)
class Change:
    document_id: str
    change_type: str
    old_path: str | None
    new_path: str | None
    content_hash: str
    created_at: datetime

    @classmethod
    def now(
        cls,
        document_id: str,
        change_type: str,
        old_path: str | None,
        new_path: str | None,
        content_hash: str,
    ) -> "Change":
        return cls(
            document_id=document_id,
            change_type=change_type,
            old_path=old_path,
            new_path=new_path,
            content_hash=content_hash,
            created_at=datetime.now(timezone.utc),
        )


@dataclass(frozen=True)
class ScanResult:
    scanned: int
    created: int
    updated: int
    renamed: int
    deleted: int
    skipped: int
    duration_ms: int | None = None

    def as_dict(self) -> dict[str, int]:
        return {
            "scanned": self.scanned,
            "created": self.created,
            "updated": self.updated,
            "renamed": self.renamed,
            "deleted": self.deleted,
            "skipped": self.skipped,
            "duration_ms": self.duration_ms,
        }


@dataclass(frozen=True)
class SyncBaseline:
    document_id: str
    base_hash: str
    base_path: str


@dataclass(frozen=True)
class SyncAction:
    kind: str
    document_id: str
    base_hash: str
    local_hash: str | None
    remote_hash: str | None
    source_path: str
    target_path: str
    body: str | None = None
    before_hash: str | None = None


@dataclass(frozen=True)
class SyncPlan:
    actions: list[SyncAction]
