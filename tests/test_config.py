from pathlib import Path

from obsidian_mysql_mcp.config import Config


def test_vault_path_is_read_from_obsidian_table(tmp_path: Path, monkeypatch):
    config_file = tmp_path / "config.local.toml"
    config_file.write_text(
        "[mysql]\nhost = \"localhost\"\n\n[obsidian]\nvault_path = \"C:/notes\"\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("OBSIDIAN_VAULT_PATH", raising=False)
    config = Config.load(config_file)
    assert config.vault_path == str(Path("C:/notes"))
    assert config.mysql_host == "localhost"


def test_password_is_not_saved(tmp_path: Path):
    config = Config(vault_path=str(tmp_path), mysql_password="secret")
    destination = tmp_path / "config.local.toml"
    config.save(destination)
    assert "secret" not in destination.read_text(encoding="utf-8")
