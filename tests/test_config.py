from pathlib import Path

import pytest

from obsidian_mysql_mcp import credentials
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


def test_password_falls_back_to_credential_store(tmp_path: Path, monkeypatch):
    config_file = tmp_path / "config.local.toml"
    config_file.write_text(
        "[mysql]\nhost = \"localhost\"\n\n[obsidian]\nvault_path = \"C:/notes\"\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("OBSIDIAN_MYSQL_PASSWORD", raising=False)
    monkeypatch.setattr(credentials, "read_password", lambda: "from-store")
    assert Config.load(config_file).mysql_password == "from-store"


def test_environment_password_wins_over_credential_store(tmp_path: Path, monkeypatch):
    config_file = tmp_path / "config.local.toml"
    config_file.write_text(
        "[obsidian]\nvault_path = \"C:/notes\"\n", encoding="utf-8"
    )
    monkeypatch.setenv("OBSIDIAN_MYSQL_PASSWORD", "from-env")
    monkeypatch.setattr(credentials, "read_password", lambda: "from-store")
    assert Config.load(config_file).mysql_password == "from-env"


def test_credential_store_can_be_disabled(tmp_path: Path, monkeypatch):
    config_file = tmp_path / "config.local.toml"
    config_file.write_text(
        "[mysql]\ncredential_target = false\n\n[obsidian]\nvault_path = \"C:/notes\"\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("OBSIDIAN_MYSQL_PASSWORD", raising=False)
    monkeypatch.setattr(credentials, "read_password", lambda: "from-store")
    assert Config.load(config_file).mysql_password == ""


class _FakeApi:
    def __init__(self, result):
        self.result = result

    def CredDeleteW(self, target, credential_type, flags):
        return self.result


def test_delete_password_reports_missing_credential(monkeypatch):
    monkeypatch.setattr(credentials, "available", lambda: True)
    monkeypatch.setattr(credentials, "_advapi32", lambda: _FakeApi(False))
    monkeypatch.setattr(credentials.ctypes, "get_last_error", lambda: 1168)
    assert credentials.delete_password() is False


def test_delete_password_raises_on_unexpected_error(monkeypatch):
    monkeypatch.setattr(credentials, "available", lambda: True)
    monkeypatch.setattr(credentials, "_advapi32", lambda: _FakeApi(False))
    monkeypatch.setattr(credentials.ctypes, "get_last_error", lambda: 5)
    with pytest.raises(credentials.CredentialError):
        credentials.delete_password()
