import gzip
import json

import pytest

from projects.seller_workspace.services.ebay.listing.schema import initialize_taxonomy_cache_schema
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.taxonomy.reference_export import (
    has_complete_aspect_reference,
    import_bulk_category_aspects,
    export_taxonomy_reference,
    parse_complete_category_tree,
    store_complete_tree,
)


def test_parse_complete_category_tree_preserves_hierarchy_and_leaf_state():
    tree_id, version, records = parse_complete_category_tree({
        "categoryTreeId": "71", "categoryTreeVersion": "120",
        "rootCategoryNode": {
            "category": {"categoryId": "0", "categoryName": "Racine"},
            "categoryTreeNodeLevel": 0,
            "childCategoryTreeNodes": [{
                "category": {"categoryId": "10", "categoryName": "Maison"},
                "categoryTreeNodeLevel": 1,
                "childCategoryTreeNodes": [{
                    "category": {"categoryId": "11", "categoryName": "Lampes"},
                    "categoryTreeNodeLevel": 2,
                }],
            }],
        },
    })
    assert (tree_id, version) == ("71", "120")
    assert [(row.category_id, row.parent_category_id, row.leaf) for row in records] == [
        ("0", None, False), ("10", "0", False), ("11", "10", True)
    ]
    assert records[-1].path == ("Racine", "Maison", "Lampes")


def _bulk_payload(version="120"):
    return {
        "categoryTreeId": "71", "categoryTreeVersion": version,
        "categoryAspects": [{
            "category": {"categoryId": "11", "categoryName": "Lampes"},
            "aspects": [{
                "localizedAspectName": "Marque",
                "aspectConstraint": {
                    "aspectMode": "FREE_TEXT", "itemToAspectCardinality": "SINGLE",
                    "aspectRequired": True, "aspectEnabledForVariations": False,
                    "aspectMaxLength": 65, "aspectUsage": "RECOMMENDED",
                    "aspectDataType": "STRING",
                },
            }],
        }],
    }


def test_bulk_aspects_are_streamed_staged_and_imported_atomically(tmp_path):
    database = tmp_path / "database.db"
    initialize_taxonomy_cache_schema(database=database, backup_dir=tmp_path / "backups")
    store_complete_tree("EBAY_FR", {
        "categoryTreeId": "71", "categoryTreeVersion": "120",
        "rootCategoryNode": {
            "category": {"categoryId": "0", "categoryName": "Racine"},
            "childCategoryTreeNodes": [{
                "category": {"categoryId": "11", "categoryName": "Lampes"},
            }],
        },
    }, database=database)
    payload = tmp_path / "aspects.json.gz"
    with gzip.open(payload, "wt", encoding="utf-8") as handle:
        json.dump(_bulk_payload(), handle)

    result = import_bulk_category_aspects("EBAY_FR", payload, database=database)

    assert result["categories"] == 1
    assert result["aspects"] == 1
    assert has_complete_aspect_reference("EBAY_FR", database=database)
    output = tmp_path / "reference"
    first = export_taxonomy_reference("EBAY_FR", output, database=database)
    second = export_taxonomy_reference("EBAY_FR", output, database=database)
    assert first.get("reused") is None
    assert second["reused"] is True


def test_bulk_aspects_wrong_version_does_not_replace_valid_cache(tmp_path):
    database = tmp_path / "database.db"
    initialize_taxonomy_cache_schema(database=database, backup_dir=tmp_path / "backups")
    store_complete_tree("EBAY_FR", {
        "categoryTreeId": "71", "categoryTreeVersion": "120",
        "rootCategoryNode": {"category": {"categoryId": "11", "categoryName": "Lampes"}},
    }, database=database)
    payload = tmp_path / "wrong.json"
    payload.write_text(json.dumps(_bulk_payload("999")), encoding="utf-8")

    with pytest.raises(ListingContractError, match="does not match"):
        import_bulk_category_aspects("EBAY_FR", payload, database=database)

    assert not has_complete_aspect_reference("EBAY_FR", database=database)
