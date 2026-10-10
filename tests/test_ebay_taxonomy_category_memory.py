import sqlite3

from projects.seller_workspace.services.ebay.taxonomy.category_memory import (
    TaxonomyCategoryMemory,
    product_family_signature,
)


def _database(tmp_path):
    database = tmp_path / "category-memory.db"
    with sqlite3.connect(database) as conn:
        conn.execute(
            """
            CREATE TABLE ebayTaxonomyTrees (
                marketplaceId TEXT PRIMARY KEY,
                categoryTreeId TEXT NOT NULL,
                categoryTreeVersion TEXT NOT NULL,
                checkedAt INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            "INSERT INTO ebayTaxonomyTrees VALUES ('EBAY_DE', '77', 'v1', 1)"
        )
    return database


def test_product_family_signature_ignores_variant_dimensions_power_and_model():
    first = product_family_signature(
        "VEVOR Magnetbohrmaschine 1450 W 12500 N tragbare Bohrmaschine X7"
    )
    second = product_family_signature(
        "VEVOR Magnetbohrmaschine 1600 W 15000 N tragbare Bohrmaschine X9"
    )

    assert first == second == "vevor magnetbohrmaschine tragbare bohrmaschine"


def test_category_memory_recommends_category_for_similar_variant(tmp_path):
    database = _database(tmp_path)
    memory = TaxonomyCategoryMemory(database, clock=lambda: 100)
    memory.remember(
        "EBAY_DE",
        "71273",
        "Magnetbohrmaschine 1450 W",
        source_type="vevor",
        source_id="01001",
        source_title="VEVOR Magnetbohrmaschine 1450 W 40 mm tragbare Bohrmaschine",
    )

    remembered = memory.recommend(
        "EBAY_DE",
        "Magnetbohrmaschine 1600 W",
        source_title="VEVOR Magnetbohrmaschine 1600 W 50 mm tragbare Bohrmaschine",
    )

    assert remembered is not None
    assert remembered.category_id == "71273"
    assert remembered.winning_query == "magnetbohrmaschine 1450 w"
    assert remembered.distinct_source_count == 1


def test_category_memory_is_scoped_by_marketplace_and_taxonomy_version(tmp_path):
    database = _database(tmp_path)
    memory = TaxonomyCategoryMemory(database, clock=lambda: 100)
    memory.remember(
        "EBAY_DE",
        "71273",
        "Magnetbohrmaschine",
        source_type="vevor",
        source_id="01001",
        source_title="VEVOR Magnetbohrmaschine 1450 W",
    )

    assert (
        memory.recommend(
            "EBAY_FR",
            "Magnetbohrmaschine",
            source_title="VEVOR Magnetbohrmaschine 1600 W",
        )
        is None
    )
    with sqlite3.connect(database) as conn:
        conn.execute(
            "UPDATE ebayTaxonomyTrees SET categoryTreeVersion='v2' WHERE marketplaceId='EBAY_DE'"
        )
    assert (
        memory.recommend(
            "EBAY_DE",
            "Magnetbohrmaschine",
            source_title="VEVOR Magnetbohrmaschine 1600 W",
        )
        is None
    )


def test_retries_do_not_inflate_acceptance_count(tmp_path):
    database = _database(tmp_path)
    memory = TaxonomyCategoryMemory(database, clock=lambda: 100)
    values = dict(
        marketplace_id="EBAY_DE",
        category_id="71273",
        winning_query="Magnetbohrmaschine",
        source_type="vevor",
        source_id="01001",
        source_title="VEVOR Magnetbohrmaschine 1450 W",
    )
    memory.remember(**values)
    memory.remember(**values)

    remembered = memory.recommend(
        "EBAY_DE",
        "Magnetbohrmaschine",
        source_title="VEVOR Magnetbohrmaschine 1600 W",
    )
    assert remembered is not None
    assert remembered.success_count == 1
    assert remembered.distinct_source_count == 1
