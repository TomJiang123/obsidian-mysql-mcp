from pathlib import Path

import pytest

from obsidian_mysql_mcp.scanner import normalize_relative_path, parse_frontmatter, scan_vault


def test_frontmatter_and_title(tmp_path: Path):
    note = tmp_path / "course" / "limits.md"
    note.parent.mkdir()
    note.write_text("---\ntitle: Limits\n---\nBody\n", encoding="utf-8")
    result = scan_vault(tmp_path)
    assert len(result) == 1
    assert result[0].title == "Limits"
    assert result[0].body == "Body\n"
    assert result[0].path == "course/limits.md"


def test_excludes_internal_folders(tmp_path: Path):
    (tmp_path / ".obsidian").mkdir()
    (tmp_path / ".obsidian" / "ignored.md").write_text("x", encoding="utf-8")
    (tmp_path / "kept.md").write_text("x", encoding="utf-8")
    assert [note.path for note in scan_vault(tmp_path)] == ["kept.md"]


def test_invalid_frontmatter_falls_back_to_body():
    data, body = parse_frontmatter("---\n[broken\n---\nText")
    assert data == {}
    assert body == "Text"


@pytest.mark.parametrize("path", ["", ".", "../secret.md", "a/../../b.md"])
def test_rejects_escaping_paths(path):
    with pytest.raises(ValueError):
        normalize_relative_path(path)
