from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

import yaml

from .models import Note

_DEFAULT_EXCLUDES = {".obsidian", ".trash", ".git", ".obsidian-dsh"}
_INVALID_CONTROL = re.compile(r"[\x00-\x1f]")


def normalize_relative_path(path: str) -> str:
    rel = path.replace("\\", "/").strip("/")
    parts = [part for part in rel.split("/") if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        raise ValueError(f"unsafe vault path: {path!r}")
    return "/".join(parts)


def document_id_for_path(path: str) -> str:
    return hashlib.sha256(normalize_relative_path(path).encode("utf-8")).hexdigest()


def split_frontmatter(text: str) -> tuple[str, str]:
    if not text.startswith("---"):
        return "", text
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return "", text
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            return "".join(lines[: index + 1]), "".join(lines[index + 1 :])
    return "", text


def parse_frontmatter(text: str) -> tuple[dict, str]:
    prefix, body = split_frontmatter(text)
    if prefix:
        raw = "".join(prefix.splitlines(keepends=True)[1:-1])
        try:
            data = yaml.safe_load(raw) or {}
        except yaml.YAMLError:
            data = {}
        if not isinstance(data, dict):
            data = {}
        return data, body
    return {}, text


def scan_vault(vault_path: str | Path, *, max_file_kb: int = 1024) -> list[Note]:
    root = Path(vault_path).resolve()
    if not root.is_dir():
        raise ValueError(f"vault is not a directory: {root}")
    notes: list[Note] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(name for name in dirnames if name not in _DEFAULT_EXCLUDES)
        for filename in sorted(filenames):
            if not filename.lower().endswith(".md"):
                continue
            absolute = Path(dirpath) / filename
            stat = absolute.stat()
            if stat.st_size > max_file_kb * 1024:
                continue
            rel = normalize_relative_path(absolute.relative_to(root).as_posix())
            raw = absolute.read_text(encoding="utf-8", errors="replace")
            frontmatter, body = parse_frontmatter(raw)
            title = str(frontmatter.get("title") or Path(rel).stem)
            notes.append(
                Note(
                    document_id=document_id_for_path(rel),
                    path=rel,
                    title=_INVALID_CONTROL.sub("", title).strip() or Path(rel).stem,
                    body=body,
                    content_hash=hashlib.sha256(raw.encode("utf-8")).hexdigest(),
                    revision=0,
                    size_bytes=len(raw.encode("utf-8")),
                    modified_ns=stat.st_mtime_ns,
                    declared_document_id=(
                        str(frontmatter["document_id"])
                        if frontmatter.get("document_id") is not None
                        else None
                    ),
                )
            )
    return notes


def resolve_write_path(vault_path: str | Path, relative_path: str) -> Path:
    root = Path(vault_path).resolve()
    target = (root / normalize_relative_path(relative_path)).resolve()
    if root != target and root not in target.parents:
        raise ValueError("write path escapes the vault")
    return target
