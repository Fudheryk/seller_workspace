import sqlite3

from projects.seller_workspace.services.ebay.taxonomy.rejection_memory import TaxonomyQueryRejectionMemory


def _database(tmp_path):
    database = tmp_path / "taxonomy-rejections.db"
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


def test_rejected_query_is_shared_by_exact_term_but_audited_per_source(tmp_path):
    memory = TaxonomyQueryRejectionMemory(_database(tmp_path), clock=lambda: 100)

    memory.record_rejection(
        "EBAY_DE",
        "Magnetbohrmaschine",
        ("10", "20"),
        source_type="vevor",
        source_id="model-a",
        product_draft_id=1,
    )
    memory.record_rejection(
        "EBAY_DE",
        "  MAGNETBOHRMASCHINE ",
        ("20", "30"),
        source_type="vevor",
        source_id="model-b",
        product_draft_id=2,
    )

    rejected = memory.get_rejection("EBAY_DE", "magnetbohrmaschine")
    assert rejected is not None
    assert rejected.category_ids == ("10", "20", "30")
    assert rejected.rejection_count == 2
    assert memory.list_source_queries(
        "EBAY_DE", source_type="vevor", source_id="model-a"
    ) == ("magnetbohrmaschine",)
    assert memory.list_source_category_ids(
        "EBAY_DE", source_type="vevor", source_id="model-a"
    ) == ("10", "20")


def test_tree_version_change_does_not_reuse_obsolete_rejection(tmp_path):
    database = _database(tmp_path)
    memory = TaxonomyQueryRejectionMemory(database, clock=lambda: 100)
    memory.record_rejection(
        "EBAY_DE",
        "Wandfräse",
        ("10",),
        source_type="vevor",
        source_id="model-a",
    )

    with sqlite3.connect(database) as conn:
        conn.execute(
            "UPDATE ebayTaxonomyTrees SET categoryTreeVersion = 'v2' "
            "WHERE marketplaceId = 'EBAY_DE'"
        )

    assert memory.get_rejection("EBAY_DE", "Wandfräse") is None


def test_positive_selection_rehabilitates_query(tmp_path):
    memory = TaxonomyQueryRejectionMemory(_database(tmp_path), clock=lambda: 100)
    memory.record_rejection(
        "EBAY_DE",
        "Endoskopkamera",
        ("10", "20"),
        source_type="vevor",
        source_id="model-a",
    )

    memory.record_acceptance("EBAY_DE", "Endoskopkamera")

    assert memory.get_rejection("EBAY_DE", "Endoskopkamera") is None
    assert memory.list_source_queries(
        "EBAY_DE", source_type="vevor", source_id="model-a"
    ) == ()
