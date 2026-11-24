"""PyInstaller entry point for the management panel and its MCP child."""

import os
import sys
from pathlib import Path


def main():
    if getattr(sys, "frozen", False):
        os.chdir(Path(sys.executable).resolve().parent)
    if "--mcp-server" in sys.argv[1:]:
        from obsidian_mysql_mcp.mcp_server import main as run_mcp

        run_mcp()
        return
    from obsidian_mysql_mcp.gui import main as run_gui

    run_gui()


if __name__ == "__main__":
    main()
