from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[3]
DOCUMENTATION = PROJECT_ROOT / "projects" / "seller_workspace" / "docs" / "PYTHON_CLI.md"
TOP_LEVEL_EXECUTION_SCRIPTS = {
    "projects/seller_workspace/scripts/checks/ae_scrap_manual.py",
    "projects/seller_workspace/scripts/checks/update_product_real_db_manual.py",
}


def test_seller_workspace_cli_entrypoints_are_documented():
    documentation = DOCUMENTATION.read_text(encoding="utf-8")
    entrypoints = set(TOP_LEVEL_EXECUTION_SCRIPTS)
    script_root = PROJECT_ROOT / "projects" / "seller_workspace" / "scripts"
    for path in script_root.rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        if '__name__ == "__main__"' in source or "__name__ == '__main__'" in source:
            entrypoints.add(path.relative_to(PROJECT_ROOT).as_posix())

    missing = sorted(path for path in entrypoints if f"`{path}`" not in documentation)
    assert missing == []
