import json

from projects.seller_workspace.scripts.maintenance.manage_ebay_category_mapping import main
from projects.seller_workspace.services.ebay.listing.schema import initialize_taxonomy_cache_schema
from projects.seller_workspace.services.ebay.taxonomy.repository import CategoryTreeMetadata, TaxonomyRepository


def test_list_reports_mapping_reuse_threshold(tmp_path, capsys):
    database = tmp_path / "database.db"
    initialize_taxonomy_cache_schema(database=database, backup_dir=tmp_path / "backups")
    repository = TaxonomyRepository(database)
    repository.save_tree_metadata(CategoryTreeMetadata("EBAY_FR", "71", "v1", 1000))
    repository.validate_category_mapping("amazon", "tapis de course", "EBAY_FR", "15280", "v1", 1001)

    assert main(["--database", str(database), "list"]) == 0
    first = json.loads(capsys.readouterr().out)["mappings"][0]
    assert first["validated_count"] == 1
    assert first["required_validations"] == 2
    assert first["reusable"] is False

    repository.validate_category_mapping("amazon", "tapis de course", "EBAY_FR", "15280", "v1", 1002)
    assert main(["--database", str(database), "list"]) == 0
    second = json.loads(capsys.readouterr().out)["mappings"][0]
    assert second["validated_count"] == 2
    assert second["reusable"] is True
