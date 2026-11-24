from __future__ import annotations

import os
import subprocess
import sys
import threading
import tkinter as tk
import urllib.request
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .config import Config
from .service import KnowledgeService


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Obsidian MySQL MCP")
        self.geometry("760x540")
        self.minsize(620, 440)
        config = Config.load()
        self.vault = tk.StringVar(value=config.vault_path)
        self.host = tk.StringVar(value=config.mysql_host)
        self.port = tk.StringVar(value=str(config.mysql_port))
        self.user = tk.StringVar(value=config.mysql_user)
        self.database = tk.StringVar(value=config.mysql_database)
        self.password = tk.StringVar(value="")
        self.mcp_port = tk.StringVar(value=str(config.mcp_port))
        self.status = tk.StringVar(value="Ready")
        self.server_process = None
        self.server_log = None
        self._build()

    def _build(self):
        frame = ttk.Frame(self, padding=18)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)
        rows = [
            ("Vault", self.vault, self._pick_vault),
            ("MySQL host", self.host, None),
            ("Port", self.port, None),
            ("User", self.user, None),
        ]
        for row, (label, variable, action) in enumerate(rows):
            ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", pady=5)
            entry = ttk.Entry(frame, textvariable=variable)
            entry.grid(row=row, column=1, sticky="ew", padx=(12, 8), pady=5)
            if action:
                ttk.Button(frame, text="Browse", command=action).grid(row=row, column=2)
        ttk.Label(frame, text="Database").grid(row=4, column=0, sticky="w", pady=5)
        ttk.Entry(frame, textvariable=self.database).grid(row=4, column=1, columnspan=2, sticky="ew", padx=(12, 0), pady=5)
        ttk.Label(frame, text="Password").grid(row=5, column=0, sticky="w", pady=5)
        ttk.Entry(frame, textvariable=self.password, show="*").grid(row=5, column=1, columnspan=2, sticky="ew", padx=(12, 0), pady=5)
        ttk.Label(frame, text="MCP port").grid(row=6, column=0, sticky="w", pady=5)
        ttk.Entry(frame, textvariable=self.mcp_port).grid(row=6, column=1, columnspan=2, sticky="ew", padx=(12, 0), pady=5)
        actions = ttk.Frame(frame)
        actions.grid(row=7, column=0, columnspan=3, sticky="ew", pady=(16, 10))
        ttk.Button(actions, text="Test connection", command=self.test_connection).pack(side="left")
        ttk.Button(actions, text="Scan index", command=lambda: self.run_task(self.scan)).pack(side="left", padx=8)
        ttk.Button(actions, text="Status", command=lambda: self.run_task(self.refresh_status)).pack(side="left")
        self.server_button = ttk.Button(actions, text="Start MCP", command=self.toggle_server)
        self.server_button.pack(side="left", padx=(8, 0))
        ttk.Button(actions, text="Check MCP", command=self.check_server).pack(side="left", padx=(8, 0))
        ttk.Button(actions, text="Save settings", command=self.save).pack(side="right")
        ttk.Label(frame, textvariable=self.status, foreground="#555").grid(row=8, column=0, columnspan=3, sticky="w")
        self.log = tk.Text(frame, height=12, wrap="word", state="disabled")
        self.log.grid(row=9, column=0, columnspan=3, sticky="nsew", pady=(12, 0))
        frame.rowconfigure(9, weight=1)
        self.protocol("WM_DELETE_WINDOW", self.close)

    def config(self):
        config = Config(
            vault_path=self.vault.get().strip(),
            mysql_host=self.host.get().strip(),
            mysql_port=int(self.port.get().strip()),
            mysql_user=self.user.get().strip(),
            mysql_database=self.database.get().strip(),
            mysql_password=self.password.get(),
            mcp_transport="streamable-http",
            mcp_port=int(self.mcp_port.get().strip()),
        )
        os.environ["OBSIDIAN_MYSQL_PASSWORD"] = config.mysql_password
        return config

    def service(self):
        return KnowledgeService.from_config(self.config())

    def _pick_vault(self):
        selected = filedialog.askdirectory(initialdir=self.vault.get() or str(Path.home()))
        if selected:
            self.vault.set(selected)

    def _write_log(self, value):
        self.log.configure(state="normal")
        self.log.insert("end", f"{value}\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _show_error(self, exc):
        self.status.set("Failed")
        messagebox.showerror("Error", str(exc))

    def run_task(self, function):
        self.status.set("Working...")

        def worker():
            try:
                result = function()
                self.status.set("Done")
                self.after(0, lambda: self._write_log(result))
            except Exception as exc:
                self.after(0, lambda error=exc: self._show_error(error))

        threading.Thread(target=worker, daemon=True).start()

    def test_connection(self):
        self.run_task(lambda: f"Connected: {self.service().repository.status()}")

    def scan(self):
        result = self.service().reindex(full=True)
        return result.as_dict()

    def refresh_status(self):
        return self.service().status()

    def save(self):
        try:
            config = self.config()
            config.save("config.local.toml")
            self.status.set("Settings saved; password was not written")
        except Exception as exc:
            messagebox.showerror("Error", str(exc))

    def toggle_server(self):
        if self.server_process and self.server_process.poll() is None:
            self.server_process.terminate()
            self.server_process = None
            if self.server_log:
                self.server_log.close()
                self.server_log = None
            self.server_button.configure(text="Start MCP")
            self.status.set("MCP server stopped")
            return
        config = self.config()
        env = os.environ.copy()
        env["OBSIDIAN_MCP_TRANSPORT"] = "streamable-http"
        env["OBSIDIAN_MCP_PORT"] = str(config.mcp_port)
        env["OBSIDIAN_VAULT_PATH"] = config.vault_path
        env["OBSIDIAN_MYSQL_HOST"] = config.mysql_host
        env["OBSIDIAN_MYSQL_PORT"] = str(config.mysql_port)
        env["OBSIDIAN_MYSQL_USER"] = config.mysql_user
        env["OBSIDIAN_MYSQL_DATABASE"] = config.mysql_database
        if getattr(sys, "frozen", False):
            command = [sys.executable, "--mcp-server"]
            workdir = str(Path(sys.executable).resolve().parent)
        else:
            command = [sys.executable, "-m", "obsidian_mysql_mcp.mcp_server"]
            workdir = str(Path.cwd())
        self.server_log = open(Path(workdir) / "mcp-server.log", "a", encoding="utf-8")
        self.server_process = subprocess.Popen(
            command,
            env=env,
            cwd=workdir,
            stdout=self.server_log,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.server_button.configure(text="Stop MCP")
        self.status.set(f"MCP endpoint: http://127.0.0.1:{config.mcp_port}/mcp")
        self.after(500, self.check_server)

    def check_server(self):
        try:
            with urllib.request.urlopen(
                f"http://127.0.0.1:{self.mcp_port.get()}/mcp", timeout=2
            ) as response:
                self._write_log(f"MCP HTTP status: {response.status}")
        except Exception as exc:
            messagebox.showerror("MCP health check", str(exc))

    def close(self):
        if self.server_process and self.server_process.poll() is None:
            self.server_process.terminate()
        if self.server_log:
            self.server_log.close()
        self.destroy()


def main():
    App().mainloop()


if __name__ == "__main__":
    main()
