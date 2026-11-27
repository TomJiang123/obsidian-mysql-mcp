from __future__ import annotations

import argparse
import getpass
import json
import sys

from . import credentials
from .config import Config
from .mcp_server import create_server
from .service import KnowledgeService
from .sync import SyncEngine


def _config(args) -> Config:
    config = Config.load(args.config)
    if args.vault:
        config = Config(
            vault_path=args.vault,
            mysql_host=config.mysql_host,
            mysql_port=config.mysql_port,
            mysql_user=config.mysql_user,
            mysql_database=config.mysql_database,
            mysql_password=config.mysql_password,
        )
    return config


def main() -> None:
    parser = argparse.ArgumentParser(prog="obsidian-mysql-mcp")
    parser.add_argument("--config", default="config.local.toml")
    parser.add_argument("--vault")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("serve")
    scan = sub.add_parser("index")
    scan.add_argument("--full", action="store_true")
    secret = sub.add_parser("password")
    secret.add_argument("action", choices=["set", "show", "clear"])
    for name in ("status", "search", "read"):
        command = sub.add_parser(name)
        if name == "search":
            command.add_argument("query")
            command.add_argument("--limit", type=int, default=10)
        elif name == "read":
            command.add_argument("path")
            command.add_argument("--max-chars", type=int, default=20000)
    sync = sub.add_parser("sync")
    sync.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if args.command == "password":
        sys.stdout.reconfigure(encoding="utf-8")
        if args.action == "set":
            if not credentials.available():
                raise SystemExit("Credential Manager is only available on Windows")
            first = getpass.getpass("MySQL password: ")
            second = getpass.getpass("Repeat password: ")
            if first != second:
                raise SystemExit("passwords do not match")
            credentials.write_password(first)
            print("Stored in Windows Credential Manager.")
        elif args.action == "show":
            stored = credentials.read_password()
            print("configured" if stored else "not configured")
        else:
            removed = credentials.delete_password()
            print("removed" if removed else "nothing stored")
        return
    config = _config(args)
    service = KnowledgeService.from_config(config)
    if args.command == "serve":
        create_server(service).run("stdio")
        return
    if args.command == "index":
        result = service.reindex(full=args.full)
    elif args.command == "status":
        service.repository.ensure_database()
        service.repository.ensure_schema()
        result = service.repository.status()
        result["vault_path"] = config.vault_path
    elif args.command == "sync":
        service.repository.ensure_database()
        service.repository.ensure_schema()
        engine = SyncEngine(service.repository, config.vault_path)
        plan = engine.plan()
        result = {
            "actions": [action.__dict__ for action in plan.actions],
            "applied": engine.apply(plan) if args.apply else [],
        }
    elif args.command == "search":
        service.repository.ensure_database()
        service.repository.ensure_schema()
        result = service.search(args.query, args.limit)
    else:
        service.repository.ensure_database()
        service.repository.ensure_schema()
        result = service.read(args.path, max_chars=args.max_chars)
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(result.as_dict() if hasattr(result, "as_dict") else result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
