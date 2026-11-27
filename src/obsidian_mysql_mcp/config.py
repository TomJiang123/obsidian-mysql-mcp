from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
import tomllib

from . import credentials


@dataclass(frozen=True)
class Config:
    vault_path: str
    mysql_host: str = "127.0.0.1"
    mysql_port: int = 3306
    mysql_user: str = "root"
    mysql_database: str = "obsidian_mysql_mcp"
    mysql_password: str = ""
    mcp_transport: str = "stdio"
    mcp_host: str = "127.0.0.1"
    mcp_port: int = 8765

    @classmethod
    def load(cls, path: str | Path | None = None) -> "Config":
        data: dict = {}
        candidate = Path(path).expanduser() if path else Path("config.local.toml")
        if candidate.is_file():
            data = tomllib.loads(candidate.read_text(encoding="utf-8"))
        obsidian = data.get("obsidian", {}) if isinstance(data.get("obsidian"), dict) else {}
        vault_path = (
            os.environ.get("OBSIDIAN_VAULT_PATH")
            or obsidian.get("vault_path")
            or data.get("vault_path")
            or str(Path.home())
        )
        mysql = data.get("mysql", {}) if isinstance(data.get("mysql"), dict) else {}
        mcp = data.get("mcp", {}) if isinstance(data.get("mcp"), dict) else {}
        password = os.environ.get("OBSIDIAN_MYSQL_PASSWORD", "")
        if not password and mysql.get("credential_target", True):
            password = credentials.read_password() or ""
        return cls(
            vault_path=str(Path(vault_path).expanduser()),
            mysql_host=os.environ.get("OBSIDIAN_MYSQL_HOST", mysql.get("host", "127.0.0.1")),
            mysql_port=int(os.environ.get("OBSIDIAN_MYSQL_PORT", mysql.get("port", 3306))),
            mysql_user=os.environ.get("OBSIDIAN_MYSQL_USER", mysql.get("user", "root")),
            mysql_database=os.environ.get(
                "OBSIDIAN_MYSQL_DATABASE", mysql.get("database", "obsidian_mysql_mcp")
            ),
            mysql_password=password,
            mcp_transport=os.environ.get("OBSIDIAN_MCP_TRANSPORT", mcp.get("transport", "stdio")),
            mcp_host=os.environ.get("OBSIDIAN_MCP_HOST", mcp.get("host", "127.0.0.1")),
            mcp_port=int(os.environ.get("OBSIDIAN_MCP_PORT", mcp.get("port", 8765))),
        )

    def save(self, path: str | Path) -> None:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        escaped_vault = self.vault_path.replace("\\", "\\\\").replace('"', '\\"')
        target.write_text(
            "[mysql]\n"
            f'host = "{self.mysql_host}"\n'
            f"port = {self.mysql_port}\n"
            f'user = "{self.mysql_user}"\n'
            f'database = "{self.mysql_database}"\n'
            "\n"
            "[obsidian]\n"
            f'vault_path = "{escaped_vault}"\n'
            "\n"
            "[mcp]\n"
            f'transport = "{self.mcp_transport}"\n'
            f'host = "{self.mcp_host}"\n'
            f"port = {self.mcp_port}\n",
            encoding="utf-8",
        )
