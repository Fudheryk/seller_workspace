import sqlite3
from decimal import Decimal

from projects.seller_workspace.services.ebay.listing.publication_linker import link_published_listing
from projects.seller_workspace.services.ebay.listing.repository import StoredProductSource
from projects.seller_workspace.services.ebay.activity import list_activity_events
from projects.seller_workspace.tests.sqlite_test_support import ensure_core_parent_tables


def _source():
    return StoredProductSource(
        capture_id=1,
        product_draft_id=2,
        source_type="amazon",
        source_id="B000TEST",
        source_url="https://www.amazon.fr/dp/B000TEST",
        raw_payload={"source_price": 28.89, "source_currency": "EUR"},
        canonical_payload={"title": "A tested backpack"},
        status="CANONICALIZED",
        captured_at=10,
        created=11,
    )


def test_link_published_listing_creates_product_catalog_and_review_listing(tmp_path):
    database = tmp_path / "link.db"
    ensure_core_parent_tables(database, shop_ids=(1, 11))
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE catalogs (id INTEGER PRIMARY KEY, shopId INTEGER UNIQUE);
            CREATE TABLE products (
                id INTEGER PRIMARY KEY, reference TEXT, url TEXT UNIQUE, title TEXT,
                price NUMERIC, quantity INTEGER DEFAULT 0, online INTEGER DEFAULT 0,
                updated INTEGER DEFAULT 0
            );
            CREATE TABLE catalogProduct (
                catalogId INTEGER, productId INTEGER, updated INTEGER DEFAULT 0,
                UNIQUE(catalogId, productId)
            );
            CREATE TABLE quantities (id INTEGER PRIMARY KEY, label TEXT UNIQUE);
            CREATE TABLE listings (
                shopId INTEGER, productId INTEGER, ebayId INTEGER, margin NUMERIC,
                stockPending INTEGER, quantityId INTEGER, updated INTEGER DEFAULT 0,
                UNIQUE(shopId, productId)
            );
            INSERT INTO catalogs VALUES (4, 1);
            INSERT INTO quantities VALUES (9, 'Validation req.');
            """
        )

    def insert_product(pairs, database_path):
        assert pairs == [("https://www.amazon.fr/dp/B000TEST", 4)]
        with sqlite3.connect(database_path) as conn:
            conn.execute(
                "INSERT INTO products (id, reference, url) VALUES (8, 'MF8', ?)",
                (pairs[0][0],),
            )

    linked = link_published_listing(
        1,
        "395678371750",
        _source(),
        Decimal("1.50"),
        database=database,
        product_inserter=insert_product,
    )

    assert linked.product_id == 8
    assert linked.reference == "MF8"
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT title, price, quantity, online FROM products WHERE id = 8"
        ).fetchone() == ("A tested backpack", 28.89, 1, 1)
        assert conn.execute("SELECT catalogId, productId FROM catalogProduct").fetchone() == (4, 8)
        assert conn.execute(
            "SELECT shopId, productId, ebayId, margin, stockPending, quantityId FROM listings"
        ).fetchone() == (1, 8, 395678371750, 1.5, 0, 9)
        assert conn.execute("SELECT source FROM ebayConfirmedListingAssociations").fetchone() == ("publication",)


def test_link_published_listing_is_idempotent_for_existing_product(tmp_path):
    database = tmp_path / "link.db"
    ensure_core_parent_tables(database, shop_ids=(1, 11))
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE catalogs (id INTEGER PRIMARY KEY, shopId INTEGER UNIQUE);
            CREATE TABLE products (id INTEGER PRIMARY KEY, reference TEXT, url TEXT UNIQUE,
              title TEXT, price NUMERIC, quantity INTEGER, online INTEGER, updated INTEGER);
            CREATE TABLE catalogProduct (catalogId INTEGER, productId INTEGER, updated INTEGER,
              UNIQUE(catalogId, productId));
            CREATE TABLE quantities (id INTEGER PRIMARY KEY, label TEXT UNIQUE);
            CREATE TABLE listings (shopId INTEGER, productId INTEGER, ebayId INTEGER, margin NUMERIC,
              stockPending INTEGER, quantityId INTEGER, updated INTEGER,
              UNIQUE(shopId, productId));
            INSERT INTO catalogs VALUES (4, 1);
            INSERT INTO products VALUES (8, 'MF8', 'https://www.amazon.fr/dp/B000TEST',
              'old', 1, 0, 0, 0);
            INSERT INTO quantities VALUES (9, 'Validation req.');
            """
        )

    def unexpected(*args, **kwargs):
        raise AssertionError("existing product must be reused")

    first = link_published_listing(
        1, "395678371750", _source(), Decimal("1.5"),
        database=database, product_inserter=unexpected,
    )
    second = link_published_listing(
        1, "395678371750", _source(), Decimal("1.5"),
        database=database, product_inserter=unexpected,
    )
    assert first == second
    activities, total = list_activity_events(1, category="association", database=database)
    assert total == 1
    assert activities[0].after["reference"] == "MF8"
    with sqlite3.connect(database) as conn:
        assert conn.execute("SELECT COUNT(*) FROM listings").fetchone() == (1,)
        assert conn.execute("SELECT source FROM ebayConfirmedListingAssociations").fetchone() == ("publication",)


def test_publication_link_is_not_deleted_by_sheet_sync(tmp_path, monkeypatch):
    monkeypatch.setattr("projects.seller_workspace.sheets.database.console", lambda *args, **kwargs: None)
    database = tmp_path / "protected-link.db"
    ensure_core_parent_tables(database, shop_ids=(1, 11))
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE catalogs (id INTEGER PRIMARY KEY, shopId INTEGER UNIQUE);
            CREATE TABLE products (id INTEGER PRIMARY KEY, reference TEXT, url TEXT UNIQUE,
              title TEXT, price NUMERIC, quantity INTEGER, online INTEGER, updated INTEGER);
            CREATE TABLE catalogProduct (catalogId INTEGER, productId INTEGER, updated INTEGER,
              UNIQUE(catalogId, productId));
            CREATE TABLE quantities (id INTEGER PRIMARY KEY, label TEXT UNIQUE);
            CREATE TABLE listings (shopId INTEGER, productId INTEGER, ebayId INTEGER, margin NUMERIC,
              stockPending INTEGER, quantityId INTEGER, updated INTEGER,
              UNIQUE(shopId, productId));
            INSERT INTO catalogs VALUES (4, 1);
            INSERT INTO products VALUES (8, 'MF8', 'https://www.amazon.fr/dp/B000TEST',
              'old', 1, 1, 1, 0);
            INSERT INTO quantities VALUES (9, 'Validation req.');
            """
        )
    link_published_listing(
        1, "395678371750", _source(), Decimal("1.5"),
        database=database, product_inserter=lambda *args, **kwargs: None,
    )
    from projects.seller_workspace.sheets.database import delete_listings

    with sqlite3.connect(database) as conn:
        cursor = conn.cursor()
        assert delete_listings(cursor, 1, {"MF8"}) == 0
        conn.commit()
        assert conn.execute("SELECT ebayId FROM listings").fetchone() == (395678371750,)


def test_restore_missing_publication_links_reattaches_orphans(tmp_path):
    database = tmp_path / "restore.db"
    ensure_core_parent_tables(database, shop_ids=(1, 11))
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE products (
                id INTEGER PRIMARY KEY, reference TEXT, url TEXT, title TEXT,
                price NUMERIC, quantity INTEGER, online INTEGER, updated INTEGER
            );
            CREATE TABLE quantities (id INTEGER PRIMARY KEY, label TEXT UNIQUE);
            CREATE TABLE listings (
                shopId INTEGER, productId INTEGER, ebayId INTEGER, margin NUMERIC,
                stockPending INTEGER, quantityId INTEGER, updated INTEGER,
                UNIQUE(shopId, productId)
            );
            CREATE TABLE ebayListingDrafts (
                id INTEGER PRIMARY KEY, shopId INTEGER, marketplaceId TEXT, sourceId TEXT,
                proposedSnapshotJson TEXT, currentSnapshotJson TEXT, status TEXT,
                reviewCount INTEGER, created INTEGER, updated INTEGER
            );
            CREATE TABLE ebayAssistedPublicationWorkflows (
                listingDraftId INTEGER PRIMARY KEY, status TEXT, feeEstimateJson TEXT,
                offerId TEXT, listingId TEXT, productId INTEGER, lastError TEXT,
                created INTEGER, updated INTEGER
            );
            INSERT INTO quantities VALUES (1, 'Suiveur'), (4, 'Validation req.');
            INSERT INTO products VALUES (8, 'MF8', 'https://www.amazon.fr/dp/B000TEST',
              'Fan', 10, 1, 1, 0);
            INSERT INTO ebayListingDrafts VALUES (
                22, 1, 'EBAY_DE', 'B000TEST', '{}', '{}', 'VALIDATED_DRAFT', 1, 1, 1
            );
            INSERT INTO ebayAssistedPublicationWorkflows VALUES (
                22, 'COMPLETED', '{"publicationMode":"immediate"}', 'offer',
                '398361456073', 8, NULL, 1, 1
            );
            """
        )
    from projects.seller_workspace.services.ebay.discovered_listings import (
        DiscoveredListingObservation,
        get_discovered_listing,
        upsert_discovered_listing,
    )
    from projects.seller_workspace.services.ebay.listing.publication_linker import restore_missing_publication_links

    upsert_discovered_listing(
        DiscoveredListingObservation(1, "EBAY_DE", "398361456073", "api", "Fan"),
        database=database,
    )

    restored = restore_missing_publication_links(database=database)

    assert [item.listing_id for item in restored] == ["398361456073"]
    discovered = get_discovered_listing(1, "398361456073", database=database)
    assert discovered.link_status == "linked"
    assert discovered.product_id == 8
    with sqlite3.connect(database) as conn:
        assert conn.execute("SELECT quantityId FROM listings").fetchone() == (1,)
        assert conn.execute("SELECT source FROM ebayConfirmedListingAssociations").fetchone() == ("publication",)



def test_link_immediate_listing_uses_follower_stock_mode(tmp_path):
    database = tmp_path / "live-link.db"
    ensure_core_parent_tables(database, shop_ids=(1, 11))
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE catalogs (id INTEGER PRIMARY KEY, shopId INTEGER UNIQUE);
            CREATE TABLE products (id INTEGER PRIMARY KEY, reference TEXT, url TEXT UNIQUE,
              title TEXT, price NUMERIC, quantity INTEGER, online INTEGER, updated INTEGER);
            CREATE TABLE catalogProduct (catalogId INTEGER, productId INTEGER, updated INTEGER,
              UNIQUE(catalogId, productId));
            CREATE TABLE quantities (id INTEGER PRIMARY KEY, label TEXT UNIQUE);
            CREATE TABLE listings (shopId INTEGER, productId INTEGER, ebayId INTEGER, margin NUMERIC,
              stockPending INTEGER, quantityId INTEGER, updated INTEGER,
              UNIQUE(shopId, productId));
            INSERT INTO catalogs VALUES (4, 1);
            INSERT INTO products VALUES (8, 'MF8', 'https://www.amazon.fr/dp/B000TEST',
              'old', 1, 1, 1, 0);
            INSERT INTO quantities VALUES (1, 'Suiveur');
            """
        )

    linked = link_published_listing(
        1,
        "395678371750",
        _source(),
        Decimal("1.5"),
        quantity_label="Suiveur",
        database=database,
        product_inserter=lambda *args, **kwargs: None,
    )

    assert linked.quantity_label == "Suiveur"
    with sqlite3.connect(database) as conn:
        assert conn.execute("SELECT quantityId FROM listings").fetchone() == (1,)


def test_link_published_listing_preserves_previous_item_id_for_same_product(tmp_path):
    database = tmp_path / "replace-link.db"
    ensure_core_parent_tables(database, shop_ids=(1, 11))
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE catalogs (id INTEGER PRIMARY KEY, shopId INTEGER UNIQUE);
            CREATE TABLE products (id INTEGER PRIMARY KEY, reference TEXT, url TEXT UNIQUE,
              title TEXT, price NUMERIC, quantity INTEGER, online INTEGER, updated INTEGER);
            CREATE TABLE catalogProduct (catalogId INTEGER, productId INTEGER, updated INTEGER,
              UNIQUE(catalogId, productId));
            CREATE TABLE quantities (id INTEGER PRIMARY KEY, label TEXT UNIQUE);
            CREATE TABLE listings (shopId INTEGER, productId INTEGER, ebayId INTEGER, margin NUMERIC,
              stockPending INTEGER, quantityId INTEGER, updated INTEGER,
              UNIQUE(shopId, productId));
            INSERT INTO catalogs VALUES (4, 1);
            INSERT INTO products VALUES (8, 'MF8', 'https://www.amazon.fr/dp/B000TEST',
              'old', 1, 1, 1, 0);
            INSERT INTO quantities VALUES (1, 'Suiveur');
            INSERT INTO listings VALUES (1, 8, 395000000001, 1.5, 0, 1, 1);
            """
        )

    linked = link_published_listing(
        1,
        "398362917687",
        _source(),
        Decimal("1.5"),
        quantity_label="Suiveur",
        database=database,
        product_inserter=lambda *args, **kwargs: None,
    )

    assert linked.listing_id == "398362917687"
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT ebayId FROM listings WHERE productId=8 ORDER BY ebayId"
        ).fetchall() == [(395000000001,), (398362917687,)]
        assert conn.execute(
            "SELECT ebayId FROM ebayConfirmedListingAssociations "
            "WHERE productId=8 ORDER BY ebayId"
        ).fetchall() == [("398362917687",)]
