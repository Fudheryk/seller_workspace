import sqlite3

import pytest

from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing.url_identity import canonical_source_identity
from projects.seller_workspace.services.ebay.listing_history import archive_listing
from projects.seller_workspace.services.ebay.listing_protection import POLICY_VIOLATION, protect_listing
from projects.seller_workspace.services.ebay.supplier_product_guard import (
    ALLOW,
    BLOCK_POLICY,
    WARN_READD,
    activate_policy_block,
    assert_supplier_product_allowed,
    backfill_active_policy_blocks,
    clear_policy_block,
    evaluate_supplier_product,
    resolve_listing_source_identity,
)


VEVOR_ID = "010992801449"


def _database(tmp_path):
    database = tmp_path / "database.db"
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            PRAGMA foreign_keys=ON;
            CREATE TABLE shops (id INTEGER PRIMARY KEY);
            CREATE TABLE providers (id INTEGER PRIMARY KEY, label TEXT);
            CREATE TABLE products (
                id INTEGER PRIMARY KEY, providerId INTEGER, reference TEXT,
                title TEXT, url TEXT, price TEXT
            );
            CREATE TABLE listings (
                shopId INTEGER NOT NULL, ebayId TEXT NOT NULL, productId INTEGER NOT NULL
            );
            INSERT INTO shops(id) VALUES (1), (11);
            INSERT INTO providers(id, label) VALUES (1, 'VEVOR');
            INSERT INTO products(id, providerId, reference, title, url, price)
            VALUES (5, 1, 'PVD000005', 'Sockets',
                    'https://www.vevor.co.uk/tools-c_1/sockets-p_010992801449', '20');
            INSERT INTO listings(shopId, ebayId, productId) VALUES (1, '398000000001', 5);
            """
        )
    return database


@pytest.mark.parametrize("host", ["vevor.fr", "vevor.de", "vevor.co.uk", "vevor.com"])
def test_vevor_country_urls_share_one_canonical_identity(host):
    assert canonical_source_identity(
        source_url=f"https://www.{host}/category/product-p_{VEVOR_ID}"
    ) == ("vevor", "10992801449")


def test_manual_removal_warns_but_can_be_explicitly_confirmed(tmp_path):
    database = _database(tmp_path)
    archive_listing(
        1, "398000000001", "manual_ended", reason_code="CostTooHigh",
        reason_text="Cost too high", database=database,
    )
    decision = evaluate_supplier_product(
        source_type="vevor", source_id=VEVOR_ID, database=database
    )
    assert decision.decision == WARN_READD
    assert decision.previous_removals[0]["reasonCode"] == "CostTooHigh"
    with pytest.raises(ListingContractError) as exc:
        assert_supplier_product_allowed(
            source_type="vevor", source_id=VEVOR_ID, database=database
        )
    assert exc.value.code == "supplier_product_readd_confirmation_required"
    assert assert_supplier_product_allowed(
        source_type="vevor", source_id=VEVOR_ID, readd_confirmed=True, database=database
    ).decision == WARN_READD


def test_policy_block_is_global_and_only_explicit_clearance_lifts_it(tmp_path):
    database = _database(tmp_path)
    activate_policy_block(
        source_type="vevor", source_id=VEVOR_ID, shop_id=1,
        marketplace_id="EBAY_DE", ebay_id="398000000001", policy_id="25097",
        policy_text="Product safety policy", source="seller_listing_audit", database=database,
    )
    decision = evaluate_supplier_product(
        source_url=f"https://www.vevor.co.uk/x-p_{VEVOR_ID}", database=database
    )
    assert decision.decision == BLOCK_POLICY
    with pytest.raises(ListingContractError) as exc:
        assert_supplier_product_allowed(
            source_type="vevor", source_id=VEVOR_ID,
            readd_confirmed=True, database=database,
        )
    assert exc.value.code == "supplier_product_policy_blocked"
    assert clear_policy_block(
        source_type="vevor", source_id=VEVOR_ID, operator="fred",
        evidence="Seller Hub confirmation", shop_id=11, database=database,
    )
    assert evaluate_supplier_product(
        source_type="vevor", source_id=VEVOR_ID, database=database
    ).decision == ALLOW


def test_existing_active_listing_policy_protection_backfills_deterministically(tmp_path):
    database = _database(tmp_path)
    protect_listing(
        1, "398000000001", POLICY_VIOLATION, source="audit",
        details={"marketplaceId": "EBAY_DE", "policyId": "25097"}, database=database,
    )
    preview = backfill_active_policy_blocks(apply=False, database=database)
    assert preview["resolvedCount"] == 1
    assert preview["appliedCount"] == 0
    applied = backfill_active_policy_blocks(apply=True, database=database)
    assert applied["appliedCount"] == 1
    repeated = backfill_active_policy_blocks(apply=True, database=database)
    assert repeated["appliedCount"] == 0
    assert repeated["alreadyActiveCount"] == 1
    assert evaluate_supplier_product(
        source_type="vevor", source_id=VEVOR_ID, database=database
    ).decision == BLOCK_POLICY
    with sqlite3.connect(database) as conn:
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_legacy_generated_sku_resolves_vevor_identity_without_title_guessing(tmp_path):
    database = _database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.execute("DELETE FROM listings")
    from projects.seller_workspace.services.ebay.listing_history import initialize_listing_history
    initialize_listing_history(database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            """INSERT INTO ebayListingHistory (
                   shopId, ebayId, state, sku, sourceReference, sourceUrl, occurredAt
               ) VALUES (1, '398000000002', 'restricted',
                         'w3-1-ebay-us-010738789837-090bd16faa06', '', '', 100)"""
        )
    assert resolve_listing_source_identity(
        1, "398000000002", database=database
    ) == ("vevor", "10738789837", "10738789837")
