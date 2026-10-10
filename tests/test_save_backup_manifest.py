from pathlib import Path

import projects.seller_workspace.scripts.maintenance.backup_project as save


def test_backup_manifest_includes_required_project_files():
    files = set(save.filesToSave())

    assert "projects/seller_workspace/data/database.db" in files
    assert "projects/seller_workspace/ops/root_crontab.txt" in files
    assert "projects/infra/dev/requirements.txt" in files
    assert "projects/infra/dev/requirements-dev.txt" in files
    assert "projects/infra/dev/pyproject.toml" in files
    assert "projects/seller_workspace/pytest.ini" in files
    assert "projects/thai_english/pytest.ini" in files
    assert "projects/breakout_ai_public/pytest.ini" in files
    assert "projects/infra/gateway/pytest.ini" in files
    assert "projects/infra/dev/.coveragerc" in files
    assert "projects/infra/dev/.flake8" in files
    assert "projects/infra/.gitignore" in files
    assert "projects/infra/.env" in files
    assert "projects/seller_workspace/data/aliexpress_tokens.json" in files
    assert "projects/seller_workspace/core/paths.py" in files
    assert "projects/seller_workspace/core/reference_codes.py" in files
    assert "projects/seller_workspace/docs/ALIEXPRESS_TOKEN_PROCEDURE.md" in files
    assert "projects/seller_workspace/docs/ALIEXPRESS_TOKEN_DIAGNOSTIC.md" in files
    assert "projects/seller_workspace/docs/PROJECT_STRUCTURE.md" in files
    assert "projects/seller_workspace/docs/PROVIDERS_REFACTOR_ROADMAP.md" in files
    assert "projects/seller_workspace/product/crawler.py" in files
    assert "projects/seller_workspace/product/crawler_config.py" in files
    assert "projects/seller_workspace/product/crawler_user_agents.py" in files
    assert "projects/seller_workspace/product/restock_alerts.py" in files
    assert "projects/seller_workspace/product/runner.py" in files
    assert "projects/seller_workspace/product/selection_repository.py" in files
    assert "projects/seller_workspace/providers/amazon/__init__.py" in files
    assert "projects/seller_workspace/providers/amazon/client.py" in files
    assert "projects/seller_workspace/providers/amazon/marketplace.py" in files
    assert "projects/seller_workspace/providers/amazon/parser.py" in files
    assert "projects/seller_workspace/providers/amazon/service.py" in files
    assert "projects/seller_workspace/providers/amazon/session.py" in files
    assert "projects/seller_workspace/providers/amazon/timing.py" in files
    assert "projects/seller_workspace/providers/aliexpress/__init__.py" in files
    assert "projects/seller_workspace/providers/aliexpress/client.py" in files
    assert "projects/seller_workspace/providers/aliexpress/parser.py" in files
    assert "projects/seller_workspace/providers/aliexpress/service.py" in files
    assert "projects/seller_workspace/providers/aliexpress/tokens.py" in files
    assert "projects/seller_workspace/providers/aosom/__init__.py" in files
    assert "projects/seller_workspace/providers/aosom/feed.py" in files
    assert "projects/seller_workspace/providers/aosom/service.py" in files
    assert "projects/seller_workspace/providers/vevor/__init__.py" in files
    assert "projects/seller_workspace/providers/vevor/parser.py" in files
    assert "projects/seller_workspace/providers/vevor/service.py" in files
    assert "projects/seller_workspace/providers/tbtrade/__init__.py" in files
    assert "projects/seller_workspace/providers/tbtrade/feed.py" in files
    assert "projects/seller_workspace/providers/tbtrade/service.py" in files
    assert "projects/seller_workspace/services/backup.py" in files
    assert "projects/seller_workspace/sheets/reference_repository.py" in files
    assert "projects/seller_workspace/shop/repository.py" in files
    assert "projects/seller_workspace/shop/action_context.py" in files
    assert "projects/seller_workspace/shop/billing.py" in files
    assert "projects/seller_workspace/shop/export_action.py" in files
    assert "projects/seller_workspace/shop/generate_links_action.py" in files
    assert "projects/seller_workspace/shop/refresh_catalogs_action.py" in files
    assert "projects/seller_workspace/shop/refresh_products_action.py" in files
    assert "projects/seller_workspace/scripts/diagnostics/diagnose_ae_token.sh" in files
    assert "projects/seller_workspace/scripts/app_actions/refreshCatalogsSheet.py" in files
    assert "projects/seller_workspace/tests/test_save_backup_manifest.py" in files
    assert "projects/seller_workspace/tests/test_ae_token_management.py" in files
    assert "projects/seller_workspace/tests/test_shop_billing.py" in files
    assert "projects/seller_workspace/tests/fixtures/amazon-source-web.txt" in files
    assert "projects/seller_workspace/tests/fixtures/amazon-source-web-nok.txt" in files
    assert "projects/infra/gateway/project-flask.service" in files


def test_backup_manifest_excludes_runtime_and_large_generated_dirs():
    files = save.filesToSave()

    excluded_roots = {
        ".git",
        ".venv",
        ".pytest_cache",
        "__pycache__",
        "backups",
        "cache",
        "locks",
        "logs",
    }
    for file in files:
        parts = set(Path(file).parts)
        assert not parts & excluded_roots

    assert "refresh_token.log" not in files
    assert "logs/refresh_token.log" not in files
