from types import SimpleNamespace
import sqlite3

import projects.seller_workspace.services.ebay.listing_audit as audit
from projects.seller_workspace.services.ebay.discovered_listings import get_discovered_listing
from projects.seller_workspace.services.ebay.listing_routes import ROUTE_SCHEMA


def _database(tmp_path):
    database = tmp_path / "route-reconciliation.db"
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE shops (id INTEGER PRIMARY KEY);
            CREATE TABLE listings (shopId INTEGER, productId INTEGER, ebayId TEXT);
            INSERT INTO shops VALUES (1);
            INSERT INTO listings VALUES (1, 42, '398363078237');
            """
        )
        conn.executescript(ROUTE_SCHEMA)
        conn.execute(
            """INSERT INTO ebayListingRoutes
               (shopId, ebayId, ebayAccountId, marketplaceId, apiModel)
               VALUES (1, '398363078237', 7, 'EBAY_FR', 'trading')"""
        )
    return database


def test_active_api_observation_repairs_legacy_trading_marketplace(monkeypatch, tmp_path):
    database = _database(tmp_path)
    monkeypatch.setattr(
        audit, "get_shop_connection", lambda *args, **kwargs: SimpleNamespace(account_id=7)
    )
    result = audit.SellerListingAudit(
        1,
        1,
        (
            audit.SellerListingAuditEntry(
                "398363078237", "EBAY_DE", "SKU-1", "trading", "inconsistent", "Active", 1
            ),
        ),
    )

    audit.persist_seller_listing_audit(result, observed_at=1_789_485_601, database=database)

    with sqlite3.connect(database) as conn:
        route = conn.execute(
            "SELECT marketplaceId, apiModel FROM ebayListingRoutes WHERE shopId=1 AND ebayId='398363078237'"
        ).fetchone()
    discovered = get_discovered_listing(1, "398363078237", database=database)
    assert route == ("EBAY_DE", "trading")
    assert discovered.marketplace_id == "EBAY_DE"
    assert discovered.link_status == "linked"
    assert discovered.conflict is None


def test_inventory_marketplace_inconsistency_stays_blocked(monkeypatch, tmp_path):
    database = _database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.execute(
            """UPDATE ebayListingRoutes
               SET apiModel='inventory', offerId='offer-1', sku='SKU-1'
               WHERE shopId=1 AND ebayId='398363078237'"""
        )
    monkeypatch.setattr(
        audit, "get_shop_connection", lambda *args, **kwargs: SimpleNamespace(account_id=7)
    )
    result = audit.SellerListingAudit(
        1,
        1,
        (
            audit.SellerListingAuditEntry(
                "398363078237", "EBAY_DE", "SKU-1", "inventory", "inconsistent", "Active", 1
            ),
        ),
    )

    audit.persist_seller_listing_audit(result, observed_at=1_789_485_601, database=database)

    discovered = get_discovered_listing(1, "398363078237", database=database)
    assert discovered.link_status == "conflict"
    assert discovered.conflict["reason"] == "remote_route_inconsistent"
