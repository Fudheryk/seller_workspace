import json

from projects.seller_workspace.scripts.maintenance.diagnose_ebay_taxonomy_cache import main
from projects.seller_workspace.services.ebay.listing.schema import initialize_taxonomy_cache_schema
from projects.seller_workspace.services.ebay.taxonomy.repository import (
    CategoryTreeMetadata,
    TaxonomyCategoryRecord,
    TaxonomyRepository,
)


def test_taxonomy_diagnostic_reports_current_cache_and_persistent_call_counts(tmp_path, capsys):
    database = tmp_path / "database.db"
    initialize_taxonomy_cache_schema(database=database, backup_dir=tmp_path / "backups")
    repository = TaxonomyRepository(database)
    repository.save_tree_metadata(CategoryTreeMetadata("EBAY_FR", "71", "2026-08", 1000))
    repository.save_query_and_categories(
        "EBAY_FR",
        "running shoes",
        "2026-08",
        (
            TaxonomyCategoryRecord(
                category_id="15709",
                parent_category_id=None,
                name="Trainers",
                path=("Trainers",),
                level=1,
                leaf=True,
            ),
        ),
        ("15709",),
        1001,
    )
    repository.record_api_call("EBAY_FR", "default_tree", 1000)
    repository.record_api_call("EBAY_FR", "category_suggestions", 1001)
    repository.record_api_call("EBAY_FR", "category_suggestions", 1002)

    assert main(["--database", str(database), "--marketplace", "EBAY_FR", "--json"]) == 0

    payload = json.loads(capsys.readouterr().out)
    report = payload["marketplaces"][0]
    assert report["marketplace_id"] == "EBAY_FR"
    assert report["current_categories"] == 1
    assert report["all_categories"] == 1
    assert report["current_queries"] == 1
    assert report["positive_queries"] == 1
    assert report["negative_queries"] == 0
    assert report["api_calls"] == [
        {"call_count": 2, "last_called_at": 1002, "operation": "category_suggestions"},
        {"call_count": 1, "last_called_at": 1000, "operation": "default_tree"},
    ]


def test_taxonomy_diagnostic_handles_an_empty_cache(tmp_path, capsys):
    database = tmp_path / "database.db"
    initialize_taxonomy_cache_schema(database=database, backup_dir=tmp_path / "backups")

    assert main(["--database", str(database)]) == 0
    assert capsys.readouterr().out.strip() == "No eBay Taxonomy cache metadata found."
