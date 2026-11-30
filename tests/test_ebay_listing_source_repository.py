import sqlite3

from dataclasses import replace

import pytest

from projects.seller_workspace.services.ebay.listing.models import CanonicalProduct, ListingContractError, SourceAlreadyCapturedError
from projects.seller_workspace.services.ebay.listing.repository import (
    canonical_product_from_stored,
    create_product_source,
    get_listing_draft_for_product,
    get_product_source,
    link_listing_draft_source,
)
from projects.seller_workspace.services.ebay.listing.schema import (
    initialize_draft_review_schema,
    initialize_listing_pipeline_audit_schema,
    initialize_source_capture_ownership_schema,
    initialize_source_capture_schema,
)
from projects.seller_workspace.tests.sqlite_test_support import ensure_core_parent_tables


def product() -> CanonicalProduct:
    return CanonicalProduct(
        source_type="amazon",
        source_id="B0FXG8GV2B",
        source_url="https://www.amazon.co.uk/dp/B0FXG8GV2B",
        title="Portable fan",
        description="Quiet USB fan",
        facts={"asin": "B0FXG8GV2B", "brand": "ACME"},
        images=("https://m.media-amazon.com/images/I/main.jpg",),
    )


def test_source_and_canonical_product_are_persisted_atomically(tmp_path):
    database = tmp_path / "database.db"
    ensure_core_parent_tables(database, shop_ids=(1, 2, 11))
    initialize_source_capture_schema(database=database, backup_dir=tmp_path / "backups")

    stored = create_product_source({"html_sha256": "abc", "title": "Portable fan"}, product(), database=database)
    reloaded = get_product_source(stored.product_draft_id, database=database)

    assert reloaded == stored
    assert stored.capture_id == 1
    assert stored.product_draft_id == 1
    assert stored.status == "CANONICALIZED"
    assert stored.raw_payload["html_sha256"] == "abc"
    assert stored.canonical_payload["images"] == ["https://m.media-amazon.com/images/I/main.jpg"]
    with sqlite3.connect(database) as conn:
        assert conn.execute("SELECT COUNT(*) FROM ebaySourceCaptures").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM ebayProductDrafts").fetchone()[0] == 1


def test_source_persistence_requires_schema_and_payload(tmp_path):
    with pytest.raises(ListingContractError, match="raw_payload"):
        create_product_source({}, product(), database=tmp_path / "database.db")
    with pytest.raises(ListingContractError, match="init_ebay_listing_schema.py"):
        create_product_source({"title": "x"}, product(), database=tmp_path / "database.db")


def test_shop_capture_strips_query_and_reuses_incomplete_source(tmp_path):
    database = tmp_path / "database.db"
    ensure_core_parent_tables(database, shop_ids=(1, 2, 11))
    backups = tmp_path / "backups"
    initialize_source_capture_schema(database=database, backup_dir=backups)
    initialize_source_capture_ownership_schema(database=database, backup_dir=backups)
    tracked = replace(
        product(),
        source_url="https://www.amazon.co.uk/dp/B0FXG8GV2B?psc=1&utm_source=ads#reviews",
    )

    first = create_product_source(
        {"html_sha256": "abc", "title": "Portable fan"},
        tracked,
        shop_id=1,
        database=database,
    )
    reused = create_product_source(
        {"html_sha256": "def", "title": "Portable fan"},
        product(),
        shop_id=1,
        database=database,
    )
    other_shop = create_product_source(
        {"html_sha256": "ghi", "title": "Portable fan"},
        product(),
        shop_id=2,
        database=database,
    )

    assert first.source_url == "https://www.amazon.co.uk/dp/B0FXG8GV2B"
    assert reused.product_draft_id == first.product_draft_id
    assert other_shop.product_draft_id != first.product_draft_id


def test_shop_capture_rejects_source_already_in_review(tmp_path):
    database = tmp_path / "database.db"
    ensure_core_parent_tables(database, shop_ids=(1, 2, 11))
    backups = tmp_path / "backups"
    initialize_source_capture_schema(database=database, backup_dir=backups)
    initialize_source_capture_ownership_schema(database=database, backup_dir=backups)
    initialize_draft_review_schema(database=database, backup_dir=backups)
    initialize_listing_pipeline_audit_schema(database=database, backup_dir=backups)
    first = create_product_source(
        {"html_sha256": "abc", "title": "Portable fan"},
        product(),
        shop_id=1,
        database=database,
    )
    with sqlite3.connect(database) as conn:
        conn.execute(
            """
            INSERT INTO ebayListingDrafts (
                shopId, marketplaceId, sourceId, proposedSnapshotJson,
                currentSnapshotJson, status
            ) VALUES (1, 'EBAY_GB', 'B0FXG8GV2B', '{}', '{}', 'NEEDS_REVIEW')
            """
        )
        conn.execute(
            "INSERT INTO ebayListingDraftSources (listingDraftId, productDraftId) VALUES (1, ?)",
            (first.product_draft_id,),
        )

    with pytest.raises(SourceAlreadyCapturedError) as exc:
        create_product_source(
            {"html_sha256": "def", "title": "Portable fan"},
            product(),
            shop_id=1,
            database=database,
        )

    assert exc.value.product_draft_id == first.product_draft_id
    assert "déjà été capturée" in str(exc.value)

    captured_on_fr = create_product_source(
        {"html_sha256": "fr", "title": "Portable fan"},
        product(),
        shop_id=1,
        marketplace_id="EBAY_FR",
        database=database,
    )
    assert captured_on_fr.product_draft_id != first.product_draft_id

    retried_on_fr = create_product_source(
        {"html_sha256": "fr-retry", "title": "Portable fan"},
        product(),
        shop_id=1,
        marketplace_id="EBAY_FR",
        database=database,
    )
    assert retried_on_fr.product_draft_id == captured_on_fr.product_draft_id

    with sqlite3.connect(database) as conn:
        conn.execute(
            """
            INSERT INTO ebayListingDrafts (
                shopId, marketplaceId, sourceId, proposedSnapshotJson,
                currentSnapshotJson, status
            ) VALUES (1, 'EBAY_FR', 'B0FXG8GV2B', '{}', '{}', 'NEEDS_REVIEW')
            """
        )
        conn.execute(
            "INSERT INTO ebayListingDraftSources (listingDraftId, productDraftId) VALUES (2, ?)",
            (captured_on_fr.product_draft_id,),
        )

    with pytest.raises(SourceAlreadyCapturedError) as fr_exc:
        create_product_source(
            {"html_sha256": "fr-again", "title": "Portable fan"},
            product(),
            shop_id=1,
            marketplace_id="EBAY_FR",
            database=database,
        )
    assert fr_exc.value.product_draft_id == captured_on_fr.product_draft_id


def test_shop_capture_refresh_updates_occupied_source(tmp_path):
    database = tmp_path / "database.db"
    ensure_core_parent_tables(database, shop_ids=(1, 2, 11))
    backups = tmp_path / "backups"
    initialize_source_capture_schema(database=database, backup_dir=backups)
    initialize_source_capture_ownership_schema(database=database, backup_dir=backups)
    initialize_draft_review_schema(database=database, backup_dir=backups)
    initialize_listing_pipeline_audit_schema(database=database, backup_dir=backups)
    first = create_product_source(
        {"html_sha256": "abc", "title": "Portable fan"},
        product(),
        shop_id=1,
        database=database,
    )
    with sqlite3.connect(database) as conn:
        conn.execute(
            """
            INSERT INTO ebayListingDrafts (
                shopId, marketplaceId, sourceId, proposedSnapshotJson,
                currentSnapshotJson, status
            ) VALUES (1, 'EBAY_GB', 'B0FXG8GV2B', '{}', '{}', 'NEEDS_REVIEW')
            """
        )
        conn.execute(
            "INSERT INTO ebayListingDraftSources (listingDraftId, productDraftId) VALUES (1, ?)",
            (first.product_draft_id,),
        )

    refreshed = create_product_source(
        {"html_sha256": "new-scrape", "title": "Portable fan"},
        replace(product(), title="Updated fan"),
        shop_id=1,
        marketplace_id="EBAY_GB",
        refresh=True,
        database=database,
    )

    assert refreshed.product_draft_id == first.product_draft_id
    assert refreshed.canonical_payload["title"] == "Updated fan"
    assert refreshed.raw_payload["html_sha256"] == "new-scrape"
    with sqlite3.connect(database) as conn:
        assert conn.execute("SELECT COUNT(*) FROM ebaySourceCaptures").fetchone()[0] == 1


def test_completed_ended_generation_does_not_block_a_republication_capture(tmp_path):
    database = tmp_path / "database.db"
    ensure_core_parent_tables(database, shop_ids=(1, 2, 11))
    backups = tmp_path / "backups"
    initialize_source_capture_schema(database=database, backup_dir=backups)
    initialize_source_capture_ownership_schema(database=database, backup_dir=backups)
    initialize_draft_review_schema(database=database, backup_dir=backups)
    initialize_listing_pipeline_audit_schema(database=database, backup_dir=backups)
    first = create_product_source(
        {"html_sha256": "old", "title": "Portable fan"},
        product(),
        shop_id=1,
        marketplace_id="EBAY_GB",
        database=database,
    )
    with sqlite3.connect(database) as conn:
        draft_id = conn.execute(
            """
            INSERT INTO ebayListingDrafts (
                shopId, marketplaceId, sourceId, proposedSnapshotJson,
                currentSnapshotJson, status
            ) VALUES (1, 'EBAY_GB', 'B0FXG8GV2B', '{}', '{}', 'VALIDATED_DRAFT')
            """
        ).lastrowid
        conn.execute(
            "INSERT INTO ebayListingDraftSources (listingDraftId, productDraftId) VALUES (?, ?)",
            (draft_id, first.product_draft_id),
        )
        conn.execute(
            """CREATE TABLE ebayAssistedPublicationWorkflows (
                   listingDraftId INTEGER PRIMARY KEY, status TEXT NOT NULL, listingId TEXT
               )"""
        )
        conn.execute(
            "INSERT INTO ebayAssistedPublicationWorkflows VALUES (?, 'COMPLETED', '111')",
            (draft_id,),
        )

    recaptured = create_product_source(
        {"html_sha256": "new", "title": "Portable fan"},
        product(),
        shop_id=1,
        marketplace_id="EBAY_GB",
        database=database,
    )

    assert recaptured.product_draft_id == first.product_draft_id
    assert recaptured.raw_payload["html_sha256"] == "new"
    assert get_listing_draft_for_product(
        first.product_draft_id, 1, database=database
    ) is None


def test_legacy_one_to_one_lineage_migrates_to_multiple_generations(tmp_path):
    database = tmp_path / "database.db"
    ensure_core_parent_tables(database, shop_ids=(1, 2, 11))
    backups = tmp_path / "backups"
    initialize_source_capture_schema(database=database, backup_dir=backups)
    initialize_draft_review_schema(database=database, backup_dir=backups)
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE VIEW ebayListingDailyMetricsCompat AS
                SELECT * FROM removedLegacyMetricTable;
            CREATE TABLE ebayListingDraftSources (
                listingDraftId INTEGER PRIMARY KEY,
                productDraftId INTEGER NOT NULL UNIQUE,
                created INTEGER NOT NULL DEFAULT (strftime('%s', 'now'))
            );
            """
        )
        product_id = conn.execute(
            """INSERT INTO ebaySourceCaptures
                   (sourceType, sourceId, sourceUrl, rawPayloadJson)
               VALUES ('amazon', 'B0FXG8GV2B', 'https://www.amazon.co.uk/dp/B0FXG8GV2B', '{}')"""
        ).lastrowid
        product_draft_id = conn.execute(
            """INSERT INTO ebayProductDrafts (sourceCaptureId, canonicalPayloadJson, status)
               VALUES (?, '{}', 'CANONICALIZED')""",
            (product_id,),
        ).lastrowid
        first_draft = conn.execute(
            """INSERT INTO ebayListingDrafts
                   (shopId, marketplaceId, sourceId, proposedSnapshotJson, currentSnapshotJson)
               VALUES (1, 'EBAY_GB', 'B0FXG8GV2B', '{}', '{}')"""
        ).lastrowid
        conn.execute(
            "INSERT INTO ebayListingDraftSources VALUES (?, ?, 100)",
            (first_draft, product_draft_id),
        )

    migration = initialize_listing_pipeline_audit_schema(
        database=database, backup_dir=backups
    )
    with sqlite3.connect(database) as conn:
        second_draft = conn.execute(
            """INSERT INTO ebayListingDrafts
                   (shopId, marketplaceId, sourceId, proposedSnapshotJson, currentSnapshotJson)
               VALUES (1, 'EBAY_GB', 'B0FXG8GV2B', '{}', '{}')"""
        ).lastrowid
    link_listing_draft_source(
        second_draft, product_draft_id, database=database
    )

    assert migration.backup_path is not None
    with sqlite3.connect(database) as conn:
        links = conn.execute(
            "SELECT listingDraftId, productDraftId FROM ebayListingDraftSources ORDER BY listingDraftId"
        ).fetchall()
    assert links == [(first_draft, product_draft_id), (second_draft, product_draft_id)]


def test_create_product_source_copies_supplier_layout_into_canonical_payload(tmp_path):
    database = tmp_path / "database.db"
    ensure_core_parent_tables(database, shop_ids=(1, 2, 11))
    initialize_source_capture_schema(database=database, backup_dir=tmp_path / "backups")
    layout = {
        "kind": "vevor_supplier_v1",
        "specs": [{"name": "Batterie", "value": "12 V"}],
        "blocks": [{"type": "banner", "url": "https://vevor-goods.vevor.net/banner.jpg"}],
    }

    stored = create_product_source(
        {"html_sha256": "abc", "title": "Portable fan", "supplier_layout": layout},
        product(),
        database=database,
    )

    assert stored.canonical_payload["supplier_layout"] == layout
    assert "supplier_layout" not in stored.canonical_payload["facts"]


def test_canonical_product_merges_supplier_text_into_description(tmp_path):
    database = tmp_path / "database.db"
    ensure_core_parent_tables(database, shop_ids=(1, 2, 11))
    initialize_source_capture_schema(database=database, backup_dir=tmp_path / "backups")
    stored = create_product_source(
        {
            "html_sha256": "abc",
            "title": "Portable fan",
            "supplier_text": "Batterie: 12 V/8 Ah\nRéservoir 15,1 L",
        },
        product(),
        database=database,
    )

    rebuilt = canonical_product_from_stored(stored)

    assert "Batterie: 12 V/8 Ah" in rebuilt.description
    assert "Quiet USB fan" in rebuilt.description
