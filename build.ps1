$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

python -m PyInstaller `
  --noconfirm `
  --clean `
  --windowed `
  --name "ObsidianMySQLMCP" `
  --paths "src" `
  --hidden-import "mcp.server.mcpserver" `
  --hidden-import "uvicorn" `
  --hidden-import "starlette" `
  --hidden-import "pymysql" `
  --exclude-module "PyQt5" `
  --exclude-module "PyQt6" `
  --exclude-module "PySide2" `
  --exclude-module "PySide6" `
  --exclude-module "pandas" `
  --exclude-module "numpy" `
  --exclude-module "scipy" `
  --exclude-module "matplotlib" `
  --exclude-module "IPython" `
  --exclude-module "jedi" `
  --exclude-module "pytest" `
  --exclude-module "dask" `
  --exclude-module "pyarrow" `
  --exclude-module "numba" `
  --exclude-module "llvmlite" `
  --exclude-module "tables" `
  --exclude-module "sqlalchemy" `
  --exclude-module "botocore" `
  --exclude-module "openpyxl" `
  --exclude-module "lxml" `
  --exclude-module "PIL" `
  --exclude-module "docutils" `
  --exclude-module "sphinx" `
  --exclude-module "babel" `
  --exclude-module "zmq" `
  --add-data "src/obsidian_mysql_mcp/schema.sql;obsidian_mysql_mcp" `
  "windows_gui.py"

if ($LASTEXITCODE -ne 0) {
  throw "PyInstaller failed with exit code $LASTEXITCODE"
}

Write-Host "Built $Root\dist\ObsidianMySQLMCP\ObsidianMySQLMCP.exe"
