import sqlite3

from projects.seller_workspace.services.ebay.listing_routes import (
    EbayListingRoute,
    get_listing_routes,
    initialize_ebay_listing_routes_schema,
    save_inventory_listing_route,
    save_trading_listing_route,
)


def test_route_migration_preserves_shop1_german_exceptions_and_inventory_offer(tmp_path):
    database = tmp_path / "routes.db"
    with sqlite3.connect(database) as conn:
        conn.executescript("""
            CREATE TABLE shops (id INTEGER PRIMARY KEY, platformId INTEGER);
            CREATE TABLE platforms (id INTEGER PRIMARY KEY, domain TEXT);
            CREATE TABLE listings (shopId INTEGER, ebayId TEXT);
            CREATE TABLE shopEbayAccounts (shopId INTEGER PRIMARY KEY, ebayAccountId INTEGER);
            CREATE TABLE ebayPendingReviewOffers (
                ebayAccountId INTEGER, marketplaceId TEXT, sku TEXT,
                offerId TEXT, listingId TEXT
            );
            INSERT INTO platforms VALUES (1, 'ebay.fr'), (2, 'ebay.co.uk');
            INSERT INTO shops VALUES (1, 1), (11, 2);
            INSERT INTO shopEbayAccounts VALUES (1, 7), (11, 8);
            INSERT INTO listings VALUES
                (1, '395678373177'), (1, '398339327597'), (11, '123');
            INSERT INTO ebayPendingReviewOffers VALUES
                (7, 'EBAY_DE', 'sku-de', 'offer-de', '398339327597');
        """)

    initialize_ebay_listing_routes_schema(database=database, backup_dir=tmp_path / "backups")
    routes = get_listing_routes(
        1, ["395678373177", "398339327597"], database=database
    )

    assert routes["395678373177"].marketplace_id == "EBAY_DE"
    assert routes["395678373177"].api_model == "trading"
    assert routes["398339327597"].api_model == "inventory"
    assert routes["398339327597"].offer_id == "offer-de"
    assert get_listing_routes(11, ["123"], database=database)["123"].marketplace_id == "EBAY_GB"


def test_inventory_route_can_replace_a_trading_route(tmp_path):
    database = tmp_path / "route.db"
    with sqlite3.connect(database) as conn:
        conn.executescript("""
            CREATE TABLE ebayListingRoutes (
                shopId INTEGER, ebayId TEXT, ebayAccountId INTEGER, marketplaceId TEXT,
                apiModel TEXT, offerId TEXT, sku TEXT, created INTEGER DEFAULT 0,
                updated INTEGER DEFAULT 0, PRIMARY KEY(shopId, ebayId)
            );
            INSERT INTO ebayListingRoutes VALUES
                (1, '123', 7, 'EBAY_DE', 'trading', NULL, NULL, 0, 0);
        """)
    save_inventory_listing_route(
        EbayListingRoute(1, "123", 7, "EBAY_DE", "inventory", "offer", "sku"),
        database=database,
    )
    route = get_listing_routes(1, ["123"], database=database)["123"]
    assert (route.api_model, route.offer_id, route.sku) == ("inventory", "offer", "sku")


def test_trading_route_is_idempotent_and_never_downgrades_inventory(tmp_path):
    database = tmp_path / "route.db"
    save_trading_listing_route(
        EbayListingRoute(15, "377673779312", 3, "EBAY_FR", "trading"),
        database=database,
    )
    save_inventory_listing_route(
        EbayListingRoute(
            15, "377673779312", 3, "EBAY_FR", "inventory", "offer", "sku"
        ),
        database=database,
    )
    save_trading_listing_route(
        EbayListingRoute(15, "377673779312", 3, "EBAY_DE", "trading"),
        database=database,
    )
    route = get_listing_routes(15, ["377673779312"], database=database)["377673779312"]
    assert (route.api_model, route.marketplace_id, route.offer_id, route.sku) == (
        "inventory",
        "EBAY_FR",
        "offer",
        "sku",
    )


def test_trading_route_remembers_confirmed_remote_sku(tmp_path):
    database = tmp_path / "routes.db"
    save_trading_listing_route(
        EbayListingRoute(
            15, "377673779312", 3, "EBAY_FR", "trading", sku="SW-ABC"
        ),
        database=database,
    )

    stored = get_listing_routes(
        15, ["377673779312"], database=database
    )["377673779312"]
    assert stored.api_model == "trading"
    assert stored.sku == "SW-ABC"
