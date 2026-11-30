import sqlite3

from projects.seller_workspace.services.shop_onboarding import provision_api_shop
from projects.seller_workspace.services.web_auth import initialize_web_auth_schema


def _database(tmp_path):
    database = tmp_path / "shop-onboarding.db"
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE providers (id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE platforms (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                domain TEXT NOT NULL UNIQUE,
                providerId INTEGER NOT NULL,
                proposed INTEGER,
                tracked INTEGER
            );
            CREATE TABLE sellers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fullname TEXT NOT NULL,
                created INTEGER,
                updated INTEGER
            );
            CREATE TABLE shops (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sellerId INTEGER NOT NULL,
                platformId INTEGER NOT NULL,
                internal INTEGER,
                email TEXT,
                created INTEGER,
                updated INTEGER
            );
            CREATE TABLE timezones (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                label TEXT NOT NULL UNIQUE
            );
            CREATE TABLE shopParameters (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                shopId INTEGER NOT NULL UNIQUE,
                gsheetId TEXT NOT NULL UNIQUE,
                email TEXT NOT NULL,
                name TEXT NOT NULL,
                shippingDelay INTEGER NOT NULL,
                defaultQuantity INTEGER NOT NULL,
                maxPendingOrder INTEGER NOT NULL,
                timezoneId INTEGER NOT NULL,
                token TEXT UNIQUE,
                created INTEGER,
                updated INTEGER
            );
            CREATE TABLE catalogs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                shopId INTEGER NOT NULL UNIQUE,
                created INTEGER,
                updated INTEGER
            );
            CREATE TABLE shopCatalog (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                shopId INTEGER NOT NULL,
                catalogId INTEGER NOT NULL,
                created INTEGER,
                updated INTEGER
            );
            CREATE TABLE features (
                id INTEGER PRIMARY KEY,
                label TEXT,
                functionName TEXT UNIQUE,
                require TEXT,
                payment INTEGER NOT NULL
            );
            CREATE TABLE shopFeatures (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                shopId INTEGER NOT NULL,
                featureId INTEGER NOT NULL,
                start INTEGER,
                end INTEGER,
                created INTEGER,
                updated INTEGER
            );
            INSERT INTO providers VALUES (7, 'eBay');
            INSERT INTO platforms (domain, providerId, proposed, tracked)
                VALUES ('ebay.fr', 7, 1, 0);
            INSERT INTO timezones (label) VALUES ('Europe/Paris'), ('Europe/London');
            INSERT INTO features VALUES (4, 'Access', 'access', NULL, 2);
            """
        )
    initialize_web_auth_schema(database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT INTO webUsers (email, passwordHash) VALUES ('seller@example.com', 'hash')"
        )
    return database


def test_provision_api_shop_creates_every_required_api_first_record(tmp_path):
    database = _database(tmp_path)

    created = provision_api_shop(
        1,
        "seller@example.com",
        "UK main store",
        "EBAY_GB",
        now=1_800_000_000,
        database=database,
    )

    assert created.shop_id == 1
    assert created.marketplace_id == "EBAY_GB"
    assert len(created.token) >= 48
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT name, shippingDelay, defaultQuantity, token FROM shopParameters WHERE shopId=1"
        ).fetchone() == ("UK main store", 5, 1, created.token)
        assert conn.execute(
            "SELECT mode FROM ebayShopIntegrationModes WHERE shopId=1"
        ).fetchone()[0] == "api"
        assert conn.execute(
            "SELECT defaultMarketplaceId FROM ebayShopPreferences WHERE shopId=1"
        ).fetchone()[0] == "EBAY_GB"
        assert conn.execute(
            "SELECT shippingDelayBusinessDays, minimumAutoStockConfidence, defaultStockMode "
            "FROM ebayMarketplaceStockSettings WHERE shopId=1 AND marketplaceId='EBAY_GB'"
        ).fetchone() == (5, 8, "Suiveur")
        assert conn.execute(
            "SELECT currencyCode, defaultPricingMode FROM ebayListingShopPricing WHERE shopId=1"
        ).fetchone() == ("GBP", "managed")
        assert conn.execute(
            "SELECT shopId FROM webUserShops WHERE userId=1"
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT f.functionName FROM shopFeatures sf JOIN features f ON f.id=sf.featureId "
            "WHERE sf.shopId=1"
        ).fetchone()[0] == "access"
        assert conn.execute(
            "SELECT domain FROM platforms p JOIN shops s ON s.platformId=p.id WHERE s.id=1"
        ).fetchone()[0] == "ebay.co.uk"
        catalog = conn.execute(
            "SELECT id, created, updated FROM catalogs WHERE shopId=1"
        ).fetchone()
        assert catalog is not None
        assert catalog[1:] == (1_800_000_000, 1_800_000_000)
        assert conn.execute(
            "SELECT catalogId FROM shopCatalog WHERE shopId=1"
        ).fetchone()[0] == catalog[0]
