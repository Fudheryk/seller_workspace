import sqlite3
import json
from decimal import Decimal

import pytest

from projects.seller_workspace.services.ebay.discovered_listings import (
    DiscoveredListingError,
    DiscoveredListingObservation,
    get_discovered_listing,
    get_custom_label_candidates,
    initialize_discovered_listings_table,
    list_discovered_listings,
    purge_ended_listing_references,
    backfill_legacy_discovered_listings,
    reconcile_discovered_listing_links,
    resolve_discovered_listing_category_id,
    upsert_discovered_listing,
)
from projects.seller_workspace.services.ebay.listing_protection import POLICY_VIOLATION, protect_listing


def _database(tmp_path):
    path = tmp_path / "discovered.db"
    with sqlite3.connect(path) as conn:
        conn.executescript("""
            CREATE TABLE shops (id INTEGER PRIMARY KEY);
            CREATE TABLE listings (shopId INTEGER, productId INTEGER, ebayId TEXT);
            INSERT INTO shops VALUES (1);
            INSERT INTO listings VALUES (1, 42, '111');
            """)
    return path


def test_ended_listing_purge_removes_operational_references_and_scrape_noise(tmp_path):
    database = tmp_path / "purge-ended.db"
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE listings (shopId INTEGER, productId INTEGER, ebayId TEXT);
            CREATE TABLE ebayListingRoutes (shopId INTEGER, ebayId TEXT);
            CREATE TABLE ebayDiscoveredListings (shopId INTEGER, ebayId TEXT);
            CREATE TABLE shops (id INTEGER PRIMARY KEY);
            CREATE TABLE ebayListingProtections (
                shopId INTEGER, ebayId TEXT, reason TEXT, source TEXT,
                detailsJson TEXT, blockedAt INTEGER DEFAULT 1,
                updated INTEGER DEFAULT 1, PRIMARY KEY(shopId, ebayId)
            );
            CREATE TABLE ebayListingSyncState (shopId INTEGER, ebayId TEXT);
            CREATE TABLE ebayListingCompliance (shopId INTEGER, ebayId TEXT);
            CREATE TABLE ebayListingAdvertisingRates (shopId INTEGER, ebayId TEXT);
            CREATE TABLE ebayConfirmedListingAssociations (shopId INTEGER, ebayId TEXT);
            CREATE TABLE ebayListingRegenerations (shopId INTEGER, ebayId TEXT);
            CREATE TABLE ebayManualListings (shopId INTEGER, ebayId TEXT);
            CREATE TABLE ebayListingDrafts (shopId INTEGER, targetEbayId TEXT, updated INTEGER);
            CREATE TABLE ebayInitialScrapeRequests (shopId INTEGER, productId INTEGER);
            CREATE TABLE ebayActivityEvents (shopId INTEGER, source TEXT, detailsJson TEXT);
            INSERT INTO listings VALUES (1, 42, '395719632034');
            INSERT INTO ebayListingRoutes VALUES (1, '395719632034');
            INSERT INTO ebayDiscoveredListings VALUES (1, '395719632034');
            INSERT INTO shops VALUES (1);
            INSERT INTO ebayListingProtections (
                shopId, ebayId, reason, source, detailsJson
            ) VALUES (1, '395719632034', 'remote_ended_or_missing', 'audit', '{}');
            INSERT INTO ebayListingSyncState VALUES (1, '395719632034');
            INSERT INTO ebayListingCompliance VALUES (1, '395719632034');
            INSERT INTO ebayListingAdvertisingRates VALUES (1, '395719632034');
            INSERT INTO ebayConfirmedListingAssociations VALUES (1, '395719632034');
            INSERT INTO ebayListingRegenerations VALUES (1, '395719632034');
            INSERT INTO ebayManualListings VALUES (1, '395719632034');
            INSERT INTO ebayListingDrafts VALUES (1, '395719632034', 1);
            INSERT INTO ebayInitialScrapeRequests VALUES (1, 42);
            INSERT INTO ebayActivityEvents VALUES (
                1, 'supplier_scrape', '{"ebayId":"395719632034","resultCode":"FETCH_FAILED"}'
            );
            """
        )

    cleanup = purge_ended_listing_references(
        1, "395719632034", database=database
    )

    assert cleanup["productIds"] == [42]
    with sqlite3.connect(database) as conn:
        for table in (
            "listings", "ebayListingRoutes", "ebayDiscoveredListings",
            "ebayListingSyncState", "ebayListingCompliance",
            "ebayListingAdvertisingRates", "ebayConfirmedListingAssociations",
            "ebayListingRegenerations", "ebayManualListings", "ebayInitialScrapeRequests",
            "ebayActivityEvents",
        ):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
        protection = conn.execute(
            "SELECT reason FROM ebayListingProtections WHERE shopId=1 AND ebayId=?",
            ("395719632034",),
        ).fetchone()
        assert protection == ("remote_ended_or_missing",)
        assert conn.execute(
            "SELECT targetEbayId FROM ebayListingDrafts"
        ).fetchone()[0] is None


def test_csv_and_api_observations_converge_on_one_listing(tmp_path):
    database = _database(tmp_path)
    csv_result = upsert_discovered_listing(
        DiscoveredListingObservation(
            1,
            "EBAY_FR",
            "111",
            "seller_hub_csv",
            title="Produit",
            available_quantity=2,
            currency="EUR",
            current_price=Decimal("19.90"),
            category_id="123",
            raw={"Listing site": "FR"},
        ),
        observed_at=100,
        database=database,
    )
    assert csv_result.link_status == "linked"
    assert csv_result.product_id == 42
    assert csv_result.seen_via_csv is True
    assert csv_result.seen_via_api is False

    api_result = upsert_discovered_listing(
        DiscoveredListingObservation(
            1,
            "EBAY_FR",
            "111",
            "api",
            title="Produit API",
            sku="SKU-1",
            available_quantity=3,
            ebay_account_id=7,
            api_model="trading",
            raw={"state": "known"},
        ),
        observed_at=200,
        database=database,
    )
    assert api_result.title == "Produit API"
    assert api_result.current_price == "19.90"
    assert api_result.seen_via_csv is True
    assert api_result.seen_via_api is True
    assert api_result.api_model == "trading"
    assert api_result.last_seen_api_at == 200
    assert csv_result.created_at > 0
    assert api_result.created_at == csv_result.created_at
    assert csv_result.to_dict()["createdAt"] == csv_result.created_at


def _insert_published_workflow_category(database, *, category_id="79657"):
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE ebayListingDrafts (
                id INTEGER PRIMARY KEY, shopId INTEGER NOT NULL,
                currentSnapshotJson TEXT NOT NULL
            );
            CREATE TABLE ebayPendingReviewOffers (
                listingDraftId INTEGER PRIMARY KEY, listingId TEXT,
                status TEXT NOT NULL, updated INTEGER NOT NULL
            );
            """
        )
        conn.execute(
            "INSERT INTO ebayListingDrafts VALUES (7, 1, ?)",
            (json.dumps({"category": {"selected_category_id": category_id}}),),
        )
        conn.execute(
            "INSERT INTO ebayPendingReviewOffers VALUES (7, '222', 'PUBLISHED_LIVE', 10)"
        )


def test_inventory_discovery_inherits_category_from_published_workflow(tmp_path):
    database = _database(tmp_path)
    _insert_published_workflow_category(database)

    listing = upsert_discovered_listing(
        DiscoveredListingObservation(
            1, "EBAY_GB", "222", "api", sku="SKU-UK", api_model="inventory"
        ),
        database=database,
    )

    assert listing.category_id == "79657"
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT categoryId FROM ebayDiscoveredListings WHERE shopId=1 AND ebayId='222'"
        ).fetchone() == ("79657",)


def test_missing_discovery_category_is_repaired_from_published_workflow(tmp_path):
    database = _database(tmp_path)
    upsert_discovered_listing(
        DiscoveredListingObservation(1, "EBAY_GB", "222", "api", api_model="inventory"),
        database=database,
    )
    _insert_published_workflow_category(database, category_id="184212")

    assert resolve_discovered_listing_category_id(1, "222", database=database) == "184212"
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT categoryId FROM ebayDiscoveredListings WHERE shopId=1 AND ebayId='222'"
        ).fetchone() == ("184212",)


def test_remote_category_remains_authoritative_over_published_workflow(tmp_path):
    database = _database(tmp_path)
    _insert_published_workflow_category(database, category_id="79657")

    listing = upsert_discovered_listing(
        DiscoveredListingObservation(
            1, "EBAY_GB", "222", "api", category_id="99999", api_model="inventory"
        ),
        database=database,
    )

    assert listing.category_id == "99999"


def test_listing_filter_accepts_an_exact_set_of_ebay_ids(tmp_path):
    database = _database(tmp_path)
    for ebay_id in ("111", "222"):
        upsert_discovered_listing(
            DiscoveredListingObservation(
                1, "EBAY_FR", ebay_id, "api", title=f"Produit {ebay_id}"
            ),
            database=database,
        )

    values, total = list_discovered_listings(
        1, ebay_ids=["222"], database=database
    )
    empty, empty_total = list_discovered_listings(
        1, ebay_ids=[], database=database
    )

    assert [value.ebay_id for value in values] == ["222"]
    assert total == 1
    assert empty == []
    assert empty_total == 0


def test_active_filter_excludes_explicit_ebay_policy_removal(tmp_path):
    database = _database(tmp_path)
    for ebay_id in ("111", "222"):
        upsert_discovered_listing(
            DiscoveredListingObservation(
                1, "EBAY_DE", ebay_id, "api", title=f"Produit {ebay_id}"
            ),
            database=database,
        )
    protect_listing(
        1,
        "222",
        POLICY_VIOLATION,
        source="ebay_inventory_update",
        details={"policyId": "25097"},
        database=database,
    )

    active, total = list_discovered_listings(
        1, remote_state="active", database=database
    )

    assert [value.ebay_id for value in active] == ["111"]
    assert total == 1


def test_unknown_listing_is_untracked_and_marketplace_mismatch_is_conflict(tmp_path):
    database = _database(tmp_path)
    first = upsert_discovered_listing(
        DiscoveredListingObservation(1, "EBAY_DE", "222", "seller_hub_csv"),
        database=database,
    )
    assert first.link_status == "untracked"
    conflict = upsert_discovered_listing(
        DiscoveredListingObservation(1, "EBAY_FR", "222", "api"),
        observed_at=300,
        database=database,
    )
    assert conflict.marketplace_id == "EBAY_DE"
    assert conflict.link_status == "conflict"
    assert conflict.conflict == {
        "reason": "marketplace_mismatch",
        "storedMarketplaceId": "EBAY_DE",
        "observedMarketplaceId": "EBAY_FR",
        "channel": "api",
        "observedAt": 300,
    }


def test_known_marketplace_enriches_unknown_without_creating_a_conflict(tmp_path):
    database = _database(tmp_path)
    upsert_discovered_listing(
        DiscoveredListingObservation(1, "EBAY_UNKNOWN", "223", "api"),
        database=database,
    )

    enriched = upsert_discovered_listing(
        DiscoveredListingObservation(1, "EBAY_US", "223", "api"),
        observed_at=301,
        database=database,
    )

    assert enriched.marketplace_id == "EBAY_US"
    assert enriched.link_status == "untracked"
    assert enriched.conflict is None


def test_unknown_observation_does_not_erase_a_known_marketplace(tmp_path):
    database = _database(tmp_path)
    upsert_discovered_listing(
        DiscoveredListingObservation(1, "EBAY_DE", "224", "api"),
        database=database,
    )

    preserved = upsert_discovered_listing(
        DiscoveredListingObservation(1, "EBAY_UNKNOWN", "224", "api"),
        observed_at=302,
        database=database,
    )

    assert preserved.marketplace_id == "EBAY_DE"
    assert preserved.link_status == "untracked"
    assert preserved.conflict is None


def test_listing_query_filters_searches_and_paginates(tmp_path):
    database = _database(tmp_path)
    for ebay_id, marketplace, title in (
        ("111", "EBAY_FR", "Lampe bureau"),
        ("222", "EBAY_DE", "Stuhl"),
        ("333", "EBAY_FR", "Lampe salon"),
    ):
        upsert_discovered_listing(
            DiscoveredListingObservation(1, marketplace, ebay_id, "api", title=title),
            database=database,
        )
    values, total = list_discovered_listings(
        1,
        marketplace_id="EBAY_FR",
        search="Lampe",
        limit=1,
        database=database,
    )
    assert total == 2
    assert len(values) == 1
    assert values[0].marketplace_id == "EBAY_FR"


def test_listing_query_filters_by_linked_supplier_host(tmp_path):
    database = _database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.execute("CREATE TABLE products (id INTEGER PRIMARY KEY, url TEXT)")
        conn.executemany(
            "INSERT INTO products VALUES (?, ?)",
            (
                (42, "https://www.vevor.de/product-p_1"),
                (43, "https://w3line.pro:2590/productId/1/skuId/2/currency/EUR/shipTo/DE"),
            ),
        )
        conn.execute("INSERT INTO listings VALUES (1, 43, '222')")
    upsert_discovered_listing(
        DiscoveredListingObservation(1, "EBAY_DE", "111", "api", product_id=42),
        database=database,
    )
    upsert_discovered_listing(
        DiscoveredListingObservation(1, "EBAY_DE", "222", "api", product_id=43),
        database=database,
    )

    vevor, vevor_total = list_discovered_listings(
        1, supplier_host="vevor.de", database=database
    )
    aliexpress, aliexpress_total = list_discovered_listings(
        1, supplier_host="aliexpress.com", database=database
    )

    assert vevor_total == 1
    assert vevor[0].ebay_id == "111"
    assert aliexpress_total == 1
    assert aliexpress[0].ebay_id == "222"


def test_listing_query_hides_ended_and_keeps_conflicts_as_issues(tmp_path):
    database = _database(tmp_path)
    upsert_discovered_listing(
        DiscoveredListingObservation(1, "EBAY_DE", "111", "api", remote_state="ended"),
        database=database,
    )
    upsert_discovered_listing(
        DiscoveredListingObservation(1, "EBAY_DE", "222", "seller_hub_csv"),
        database=database,
    )
    upsert_discovered_listing(
        DiscoveredListingObservation(1, "EBAY_FR", "222", "api"),
        database=database,
    )
    upsert_discovered_listing(
        DiscoveredListingObservation(1, "EBAY_FR", "333", "api", remote_state="active"),
        database=database,
    )

    values, total = list_discovered_listings(1, database=database)
    assert total == 2
    assert {value.ebay_id for value in values} == {"222", "333"}

    issues, issue_total = list_discovered_listings(1, issues_only=True, database=database)
    assert issue_total == 1
    assert {value.ebay_id for value in issues} == {"222"}

    ended, ended_total = list_discovered_listings(1, remote_state="ended", database=database)
    assert ended_total == 1
    assert ended[0].ebay_id == "111"


@pytest.mark.parametrize(
    "observation",
    [
        DiscoveredListingObservation(0, "EBAY_FR", "1", "api"),
        DiscoveredListingObservation(1, "EBAY_CA", "1", "api"),
        DiscoveredListingObservation(1, "EBAY_FR", "abc", "api"),
        DiscoveredListingObservation(1, "EBAY_FR", "1", "unknown"),
        DiscoveredListingObservation(1, "EBAY_FR", "1", "api", available_quantity=-1),
    ],
)
def test_invalid_observation_is_rejected(tmp_path, observation):
    with pytest.raises(DiscoveredListingError):
        upsert_discovered_listing(observation, database=_database(tmp_path))


def test_missing_listing_returns_none(tmp_path):
    assert get_discovered_listing(1, "999", database=_database(tmp_path)) is None


def test_historical_mapping_is_reconciled_without_an_ebay_call(tmp_path):
    database = _database(tmp_path)
    result = upsert_discovered_listing(
        DiscoveredListingObservation(1, "EBAY_FR", "222", "seller_hub_csv"),
        database=database,
    )
    assert result.link_status == "untracked"

    with sqlite3.connect(database) as conn:
        conn.execute("INSERT INTO listings VALUES (1, 84, '222')")
    summary = reconcile_discovered_listing_links(1, reconciled_at=500, database=database)

    assert summary.linked == 1
    linked = get_discovered_listing(1, "222", database=database)
    assert linked.product_id == 84
    assert linked.link_status == "linked"
    assert linked.updated_at == 500


def test_reconciliation_untracks_removed_mapping_and_preserves_ignored(tmp_path):
    database = _database(tmp_path)
    upsert_discovered_listing(
        DiscoveredListingObservation(1, "EBAY_FR", "111", "api"),
        database=database,
    )
    upsert_discovered_listing(
        DiscoveredListingObservation(1, "EBAY_FR", "222", "api"),
        database=database,
    )
    with sqlite3.connect(database) as conn:
        conn.execute("DELETE FROM listings WHERE ebayId='111'")
        conn.execute("UPDATE ebayDiscoveredListings SET linkStatus='ignored' WHERE ebayId='222'")

    summary = reconcile_discovered_listing_links(1, database=database)

    assert summary.untracked == 1
    assert summary.unchanged == 1
    assert get_discovered_listing(1, "111", database=database).product_id is None
    assert get_discovered_listing(1, "222", database=database).link_status == "ignored"


def test_duplicate_historical_mapping_becomes_a_reviewable_conflict(tmp_path):
    database = _database(tmp_path)
    upsert_discovered_listing(
        DiscoveredListingObservation(1, "EBAY_FR", "333", "api"),
        database=database,
    )
    with sqlite3.connect(database) as conn:
        conn.executemany("INSERT INTO listings VALUES (1, ?, '333')", [(10,), (11,)])

    summary = reconcile_discovered_listing_links(1, reconciled_at=600, database=database)

    assert summary.conflicts == 1
    conflict = get_discovered_listing(1, "333", database=database)
    assert conflict.link_status == "conflict"
    assert conflict.product_id is None
    assert conflict.conflict == {
        "productIds": [10, 11],
        "reason": "duplicate_historical_mapping",
        "reconciledAt": 600,
    }


def test_custom_label_candidate_is_unique_shop_scoped_and_not_associated(tmp_path):
    database = _database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.executescript("""
            CREATE TABLE products (
                id INTEGER PRIMARY KEY, reference TEXT, title TEXT, url TEXT
            );
            CREATE TABLE catalogs (id INTEGER PRIMARY KEY, shopId INTEGER);
            CREATE TABLE catalogProduct (catalogId INTEGER, productId INTEGER);
            INSERT INTO catalogs VALUES (7, 1), (8, 2);
            INSERT INTO products VALUES
                (50, 'REF-SAFE', 'Produit sûr', 'https://supplier.test/safe'),
                (51, 'REF-LINKED', 'Déjà lié', 'https://supplier.test/linked'),
                (52, 'REF-OTHER', 'Autre shop', 'https://supplier.test/other');
            INSERT INTO catalogProduct VALUES (7, 50), (7, 51), (8, 52);
            INSERT INTO listings VALUES (1, 51, '999');
            """)

    candidates = get_custom_label_candidates(
        1,
        ["REF-SAFE", "REF-LINKED", "REF-OTHER", "UNKNOWN"],
        database=database,
    )

    assert candidates == {
        "REF-SAFE": {
            "kind": "custom_label_exact",
            "customLabel": "REF-SAFE",
            "productId": 50,
            "reference": "REF-SAFE",
            "title": "Produit sûr",
            "sourceUrl": "https://supplier.test/safe",
            "requiresConfirmation": True,
        }
    }
    with sqlite3.connect(database) as conn:
        assert conn.execute("SELECT COUNT(*) FROM listings WHERE productId=50").fetchone()[0] == 0


def test_legacy_manual_and_api_observations_can_be_backfilled_idempotently(tmp_path):
    database = _database(tmp_path)
    audit_payload = {
        "entries": [
            {
                "ebayId": "222",
                "marketplaceId": "EBAY_DE",
                "sku": "SKU-2",
                "apiModel": "trading",
                "state": "new",
                "title": "API item",
                "quantityAvailable": 4,
            },
            {
                "ebayId": "333",
                "marketplaceId": "",
                "sku": "",
                "apiModel": "unknown",
                "state": "inconsistent",
            },
        ]
    }
    with sqlite3.connect(database) as conn:
        conn.executescript("""
            CREATE TABLE ebayManualListings (
                shopId INTEGER, marketplaceId TEXT, ebayId TEXT, title TEXT,
                customLabel TEXT, availableQuantity INTEGER, listingFormat TEXT,
                currency TEXT, currentPrice TEXT, categoryName TEXT,
                categoryId TEXT, productId INTEGER, rawJson TEXT, importedAt INTEGER
            );
            CREATE TABLE ebayShopEnrollmentDiscovery (
                shopId INTEGER, listingAuditJson TEXT, lastCompletedAt INTEGER
            );
            CREATE TABLE shopEbayAccounts (shopId INTEGER, ebayAccountId INTEGER);
            INSERT INTO ebayManualListings VALUES
                (1, 'EBAY_FR', '111', 'CSV item', 'SKU-1', 2, 'FIXED_PRICE',
                 'EUR', '19.90', 'Lampes', '123', 42, '{}', 100);
            INSERT INTO shopEbayAccounts VALUES (1, 7);
            """)
        conn.execute(
            "INSERT INTO ebayShopEnrollmentDiscovery VALUES (1, ?, 200)",
            (json.dumps(audit_payload),),
        )

    first = backfill_legacy_discovered_listings(1, database=database)
    second = backfill_legacy_discovered_listings(1, database=database)

    assert first == second == {"sellerHubCsv": 1, "apiAudit": 2}
    values, total = list_discovered_listings(1, database=database)
    assert total == 3
    assert {value.ebay_id for value in values} == {"111", "222", "333"}
    assert get_discovered_listing(1, "111", database=database).product_id == 42
    assert get_discovered_listing(1, "222", database=database).ebay_account_id == 7
    unknown = get_discovered_listing(1, "333", database=database)
    assert unknown.marketplace_id == "EBAY_UNKNOWN"
    assert unknown.link_status == "conflict"


def test_existing_discovery_table_is_extended_for_listing_images(tmp_path):
    database = tmp_path / "legacy.db"
    with sqlite3.connect(database) as conn:
        conn.execute(
            "CREATE TABLE ebayDiscoveredListings "
            "(shopId INTEGER, ebayId TEXT, marketplaceId TEXT, "
            "linkStatus TEXT, remoteState TEXT, productId INTEGER)"
        )

    initialize_discovered_listings_table(database)

    with sqlite3.connect(database) as conn:
        columns = {
            str(row[1])
            for row in conn.execute(
                "PRAGMA table_info(ebayDiscoveredListings)"
            ).fetchall()
        }
    assert "imageUrl" in columns



def test_api_audit_backfill_preserves_removed_restriction_state(tmp_path):
    database = _database(tmp_path)
    audit_payload = {
        "entries": [
            {
                "ebayId": "444",
                "marketplaceId": "EBAY_DE",
                "apiModel": "trading",
                "state": "EBAY_RESTRICTION_ACTIVE",
                "restrictionSubstatus": "removed",
            },
            {
                "ebayId": "555",
                "marketplaceId": "EBAY_FR",
                "apiModel": "trading",
                "state": "EBAY_RESTRICTION_ACTIVE",
                "restrictionSubstatus": "correctable",
            },
            {
                "ebayId": "666",
                "marketplaceId": "EBAY_DE",
                "apiModel": "trading",
                "state": "known",
            },
        ]
    }

    with sqlite3.connect(database) as conn:
        conn.execute(
            """
            CREATE TABLE ebayShopEnrollmentDiscovery (
                shopId INTEGER,
                listingAuditJson TEXT,
                lastCompletedAt INTEGER
            )
            """
        )
        conn.execute(
            "INSERT INTO ebayShopEnrollmentDiscovery VALUES (1, ?, 200)",
            (json.dumps(audit_payload),),
        )

    for _ in range(2):
        counts = backfill_legacy_discovered_listings(1, database=database)
        assert counts["apiAudit"] == 3
        assert get_discovered_listing(
            1, "444", database=database
        ).remote_state == "ended"
        assert get_discovered_listing(
            1, "555", database=database
        ).remote_state == "active"
        assert get_discovered_listing(
            1, "666", database=database
        ).remote_state == "active"



def test_removed_policy_listing_cannot_be_reactivated_by_api_observation(tmp_path):
    database = _database(tmp_path)

    upsert_discovered_listing(
        DiscoveredListingObservation(
            1, "EBAY_DE", "111", "api",
            title="Annonce supprimee",
            remote_state="ended",
        ),
        database=database,
    )

    protect_listing(
        1, "111", POLICY_VIOLATION,
        source="seller_listing_audit",
        details={
            "restrictionSubstatus": "removed",
            "adminEnded": True,
        },
        database=database,
    )

    upsert_discovered_listing(
        DiscoveredListingObservation(
            1, "EBAY_DE", "111", "api",
            title="Ancienne observation active",
            remote_state="active",
        ),
        database=database,
    )

    listing = get_discovered_listing(1, "111", database=database)
    assert listing is not None
    assert listing.remote_state == "ended"
    assert listing.product_id == 42
    assert listing.link_status == "linked"

    with sqlite3.connect(database) as conn:
        protection = conn.execute(
            """
            SELECT reason, detailsJson
            FROM ebayListingProtections
            WHERE shopId=1 AND ebayId='111'
            """
        ).fetchone()

    assert protection is not None
    assert protection[0] == POLICY_VIOLATION
    assert json.loads(protection[1])["restrictionSubstatus"] == "removed"

    upsert_discovered_listing(
        DiscoveredListingObservation(
            1, "EBAY_FR", "222", "api",
            remote_state="ended",
        ),
        database=database,
    )
    protect_listing(
        1, "222", POLICY_VIOLATION,
        source="seller_listing_audit",
        details={"restrictionSubstatus": "correctable"},
        database=database,
    )
    upsert_discovered_listing(
        DiscoveredListingObservation(
            1, "EBAY_FR", "222", "api",
            remote_state="active",
        ),
        database=database,
    )

    assert get_discovered_listing(
        1, "222", database=database
    ).remote_state == "active"
