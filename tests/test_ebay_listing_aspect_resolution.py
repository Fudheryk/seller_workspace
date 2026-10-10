import sqlite3

from projects.seller_workspace.services.ebay.listing.aspect_resolution import (
    AspectResolution,
    aspect_resolution_metrics,
    configure_concept_alias,
    find_concept_aspect,
    record_aspect_resolution,
    resolve_concept_value,
)
from projects.seller_workspace.services.ebay.listing.models import AspectDefinition


def aspect(name, *, required=False, mode="SELECTION_ONLY", values=("1 an",)):
    return AspectDefinition(
        name, required, mode, "SINGLE", values,
        usage="REQUIRED" if required else "OPTIONAL",
        data_type="STRING",
        variation_specific=False,
    )


def test_alias_can_be_configured_without_code_change(tmp_path):
    database = tmp_path / "database.db"
    definitions = (aspect("Durée garantie du fabricant"),)

    assert find_concept_aspect(
        "manufacturer_warranty", "EBAY_FR", definitions, database=database
    ) is None
    configure_concept_alias(
        "manufacturer_warranty", "EBAY_FR", "Durée garantie du fabricant",
        priority=1, database=database,
    )

    assert find_concept_aspect(
        "manufacturer_warranty", "EBAY_FR", definitions, database=database
    ) == definitions[0]


def test_optional_mismatch_and_required_missing_are_distinct(tmp_path):
    database = tmp_path / "database.db"
    optional = resolve_concept_value(
        "manufacturer_warranty", "EBAY_FR", (aspect("Garantie fabricant", values=("2 ans",)),),
        ("1 an",), database=database,
    )
    required = resolve_concept_value(
        "manufacturer_warranty", "EBAY_FR",
        (aspect("Garantie fabricant", required=True, values=("2 ans",)),),
        ("1 an",), database=database,
    )

    assert optional.outcome == "value_mismatch"
    assert required.outcome == "required_missing"


def test_metrics_are_scoped_by_shop_and_category(tmp_path):
    database = tmp_path / "database.db"
    definition = aspect("Garantie fabricant")
    record_aspect_resolution(
        AspectResolution("manufacturer_warranty", definition, "1 an", "1 an", "resolved"),
        shop_id=1, ebay_id="111", marketplace_id="EBAY_FR", category_id="123",
        now=2_000_000_000, database=database,
    )
    record_aspect_resolution(
        AspectResolution("manufacturer_warranty", definition, "3 ans", None, "value_mismatch"),
        shop_id=1, ebay_id="112", marketplace_id="EBAY_FR", category_id="123",
        now=2_000_000_000, database=database,
    )
    record_aspect_resolution(
        AspectResolution("manufacturer_warranty", definition, "1 an", "1 an", "resolved"),
        shop_id=2, ebay_id="211", marketplace_id="EBAY_FR", category_id="123",
        now=2_000_000_000, database=database,
    )

    metrics = aspect_resolution_metrics(days=3650, shop_id=1, database=database)

    assert metrics == ({
        "marketplaceId": "EBAY_FR", "categoryId": "123",
        "concept": "manufacturer_warranty", "attempts": 2,
        "resolved": 1, "transmissionRate": 0.5,
    },)
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM ebayAspectResolutionEvents"
        ).fetchone()[0] == 3
