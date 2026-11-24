from importlib.resources import files


def test_schema_is_package_data():
    schema = files("obsidian_mysql_mcp").joinpath("schema.sql").read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS documents" in schema


def test_build_script_checks_pyinstaller_exit_code():
    from pathlib import Path

    script = (Path(__file__).parents[1] / "build.ps1").read_text(encoding="utf-8")
    assert "--exclude-module" in script
    assert "$LASTEXITCODE" in script
