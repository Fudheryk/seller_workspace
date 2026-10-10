from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[3]
SOURCE_SUFFIXES = {".js", ".ps1", ".py"}
IGNORED_PARTS = {".git", ".pytest_cache", ".venv", "backups", "logs"}
LEGACY_DOMAIN = "michevre.chickenkiller.com"
ALLOWED_COMPATIBILITY_FILES = {
    Path("projects/seller_workspace/core/url_utils.py"),
    Path("projects/seller_workspace/providers/aliexpress/parser.py"),
    Path("projects/seller_workspace/sheets/processing.py"),
    Path("projects/seller_workspace/sheets/shop_product_database.py"),
    Path("projects/seller_workspace/scripts/maintenance/migrate_internal_product_urls.py"),
    Path("projects/seller_workspace/services/ebay/discovered_listings.py"),
    Path("projects/seller_workspace/services/ebay/shop_overview_api.py"),
    Path("projects/seller_workspace/tests/test_aliexpress_helpers_unit.py"),
    Path("projects/seller_workspace/tests/test_internal_product_url_migration.py"),
    Path("projects/seller_workspace/tests/test_sheets_generate_links.py"),
    Path("projects/seller_workspace/tests/test_sheets_processing.py"),
    Path("projects/seller_workspace/tests/test_internal_product_url_sources.py"),
}


def test_legacy_internal_domain_is_only_used_for_compatibility():
    unexpected = []
    for path in PROJECT_ROOT.rglob("*"):
        if not path.is_file() or path.suffix not in SOURCE_SUFFIXES:
            continue
        relative_path = path.relative_to(PROJECT_ROOT)
        if any(part in IGNORED_PARTS for part in relative_path.parts):
            continue
        source = path.read_text(encoding="utf-8", errors="replace").replace(r"\.", ".")
        if LEGACY_DOMAIN in source and relative_path not in ALLOWED_COMPATIBILITY_FILES:
            unexpected.append(str(relative_path))

    assert unexpected == []
