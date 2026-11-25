from __future__ import annotations

from collections import Counter
from dataclasses import replace
from datetime import datetime, timezone
from time import monotonic

from .models import Note, ScanResult, TOMBSTONE_HASH
from .repository import DocumentRepository
from .scanner import scan_vault


class Indexer:
    def __init__(self, repository: DocumentRepository, vault_path: str):
        self.repository = repository
        self.vault_path = vault_path

    def scan(self, *, full: bool = False) -> ScanResult:
        started = monotonic()
        incoming = scan_vault(self.vault_path)
        existing = self._existing_notes()
        by_path = {note.path: note for note in existing}
        by_hash = _hash_index(existing)
        incoming_paths = {note.path for note in incoming}
        seen_ids: set[str] = set()
        counts = Counter(scanned=len(incoming))

        for note in incoming:
            current = by_path.get(note.path)
            if current is None:
                current = self._claim_rename(note, by_hash, incoming_paths, seen_ids)
                change_type = "rename" if current else "create"
            else:
                change_type = "update" if current.content_hash != note.content_hash else "skip"

            if change_type == "skip":
                counts["skipped"] += 1
                seen_ids.add(current.document_id)
                self.repository.set_baseline(
                    current.document_id, note.content_hash, note.path
                )
                continue
            if change_type == "rename":
                counts["renamed"] += 1
                seen_ids.add(current.document_id)
                stored = self.repository.upsert(
                    replace(note, document_id=current.document_id),
                    "rename",
                    current.path,
                )
            else:
                counts["updated" if change_type == "update" else "created"] += 1
                stored = self.repository.upsert(note, change_type)
            self.repository.set_baseline(
                stored.document_id, stored.content_hash, stored.path
            )
            seen_ids.add(stored.document_id)

        deletions_enabled = full or _same_boundary(incoming, existing)
        for note in existing if deletions_enabled else ():
            if note.document_id not in seen_ids:
                self.repository.mark_deleted(note.document_id, note.path)
                self.repository.set_baseline(
                    note.document_id, TOMBSTONE_HASH, note.path
                )
                counts["deleted"] += 1

        scan_time = datetime.now(timezone.utc).isoformat()
        self.repository.last_scan = scan_time
        self.repository.set_meta("last_scan", scan_time)
        return ScanResult(
            scanned=counts["scanned"],
            created=counts["created"],
            updated=counts["updated"],
            renamed=counts["renamed"],
            deleted=counts["deleted"],
            skipped=counts["skipped"],
            duration_ms=int((monotonic() - started) * 1000),
        )

    def _existing_notes(self) -> list[Note]:
        return self.repository.all_notes()

    @staticmethod
    def _claim_rename(
        note: Note,
        by_hash: dict[str, list[Note]],
        incoming_paths: set[str],
        seen_ids: set[str],
    ):
        candidates = by_hash.get(note.content_hash, [])
        for candidate in candidates:
            if candidate.path not in incoming_paths and candidate.document_id not in seen_ids:
                candidates.remove(candidate)
                return candidate
        return None


def _hash_index(notes: list[Note]) -> dict[str, list[Note]]:
    index: dict[str, list[Note]] = {}
    for note in notes:
        index.setdefault(note.content_hash, []).append(note)
    return index


def _same_boundary(incoming: list[Note], existing: list[Note]) -> bool:
    """Missing rows only mean deletion when the scan saw the normal vault population."""
    if not existing:
        return True
    return len(incoming) >= max(1, len(existing) // 2)
