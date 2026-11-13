from types import SimpleNamespace
import sqlite3
import time

import projects.seller_workspace.services.ebay.listing_audit as audit
from projects.seller_workspace.services.ebay.client import EbayApiError, EbaySellerListing
from projects.seller_workspace.services.ebay.listing_routes import EbayListingRoute
from projects.seller_workspace.services.ebay.discovered_listings import get_discovered_listing
from projects.seller_workspace.services.ebay.listing_protection import POLICY_VIOLATION, REMOTE_ENDED, get_listing_protection


def test_risk_pattern_covers_german_heat_press_synonyms():
    for title in (
        "VEVOR Wärmepresse 38x38 cm Sublimationsdrucker Transfer",
        "VEVOR Waermepresse 38x38 cm",
        "VEVOR 6 in 1 Heißpresse 38 x 30 cm",
        "VEVOR 6 in 1 Heisspresse 38 x 30 cm",
    ):
        assert audit._RISK_PATTERN.search(title), title


def test_risk_pattern_covers_compound_french_pneumatic_jacks():
    for title in (
        "VEVOR Cric Pneumatique 3 T Coussin d'Air",
        "VEVOR Cric Bouteille Hydraulique Pneumatique 20 T",
        "VEVOR Cric Moto Hydraulique Pneumatique 680 kg",
    ):
        assert audit._RISK_PATTERN.search(title), title


def test_risk_pattern_covers_german_pneumatic_bottle_jacks():
    for title in (
        "VEVOR pneumatischer Flaschenheber 20 t mit Pumpe",
        "VEVOR pneumatischer Flaschenheber 32 t Wagenheber",
    ):
        assert audit._RISK_PATTERN.search(title), title


def test_seller_listing_audit_is_read_only_and_classifies_differences(monkeypatch):
    monkeypatch.setattr(
        audit, "get_shop_connection", lambda *args, **kwargs: SimpleNamespace(account_id=7)
    )
    monkeypatch.setattr(
        audit,
        "get_shop_listing_routes",
        lambda *args, **kwargs: (
            EbayListingRoute(1, "111", 7, "EBAY_DE", "trading"),
            EbayListingRoute(1, "333", 7, "EBAY_FR", "inventory", "offer-3", "sku-3"),
            EbayListingRoute(1, "444", 7, "EBAY_DE", "trading"),
        ),
    )

    class Client:
        def get_active_listings(self):
            return (
                EbaySellerListing("111", "sku-1", "EBAY_DE", "Known", 1),
                EbaySellerListing("222", "sku-2", "EBAY_GB", "New", 2),
                EbaySellerListing("333", "sku-3", "EBAY_DE", "Mismatch", 0),
            )

    result = audit.audit_shop_seller_listings(
        1, database=":memory:", client=Client()
    )
    by_id = {entry.ebay_id: entry for entry in result.entries}
    assert by_id["111"].state == "known"
    assert (by_id["222"].state, by_id["222"].api_model) == ("new", "unknown")
    assert by_id["333"].state == "inconsistent"
    assert by_id["444"].state == "missing_unconfirmed"
    assert result.to_dict()["counts"] == {
        "inconsistent": 1,
        "known": 1,
        "missing_unconfirmed": 1,
        "new": 1,
    }
    assert by_id["222"].title == "New"
    assert by_id["222"].quantity_available == 2


def test_audit_uses_remote_marketplace_when_historical_route_is_unknown(monkeypatch):
    monkeypatch.setattr(
        audit, "get_shop_connection", lambda *args, **kwargs: SimpleNamespace(account_id=7)
    )
    monkeypatch.setattr(
        audit,
        "get_shop_listing_routes",
        lambda *args, **kwargs: (
            EbayListingRoute(1, "111", 7, "EBAY_UNKNOWN", "trading"),
        ),
    )

    class Client:
        def get_active_listings(self):
            return (EbaySellerListing("111", "", "EBAY_US", "Motors item", 0),)

    result = audit.audit_shop_seller_listings(1, database=":memory:", client=Client())

    assert result.entries[0].marketplace_id == "EBAY_US"
    assert result.entries[0].state == "known"


def test_audit_prefers_seller_hub_active_list_and_resolves_new_marketplace(monkeypatch):
    monkeypatch.setattr(
        audit, "get_shop_connection", lambda *args, **kwargs: SimpleNamespace(account_id=7)
    )
    monkeypatch.setattr(audit, "get_shop_listing_routes", lambda *args, **kwargs: ())

    class Client:
        def get_active_listings(self):
            raise AssertionError("GetSellerList must not hide Seller Hub items")

        def get_my_ebay_active_listings(self):
            return (
                EbaySellerListing(
                    "920005600402", "W3I-I3DENFYCU64PTOHG",
                    "EBAY_UNKNOWN", "Ultraschallreiniger", 1,
                ),
            )

        def get_listing_administrative_status(self, item_id):
            assert item_id == "920005600402"
            return SimpleNamespace(marketplace_id="EBAY_DE")

    result = audit.audit_shop_seller_listings(1, database=":memory:", client=Client())

    assert result.remote_count == 1
    assert result.entries[0].marketplace_id == "EBAY_DE"
    assert result.entries[0].state == "new"


def test_active_list_administrative_signal_overrides_active_membership(monkeypatch):
    monkeypatch.setattr(audit, "get_shop_connection", lambda *args, **kwargs: SimpleNamespace(account_id=7))
    monkeypatch.setattr(
        audit, "get_shop_listing_routes",
        lambda *args, **kwargs: (EbayListingRoute(1, "123", 7, "EBAY_DE", "trading"),),
    )

    class Client:
        def get_my_ebay_active_listings(self):
            return (EbaySellerListing(
                "123", "sku", "EBAY_DE", "Heat press", 1,
                listing_status="Active", listing_on_hold=True,
            ),)

        def get_administratively_ended_listings(self):
            return ()

        def get_listing_administrative_status(self, item_id):
            return SimpleNamespace(
                item_id=item_id, admin_ended=False, listing_on_hold=True,
                listing_status="Active", policy_id="P", policy_text="Safety",
            )

    result = audit.audit_shop_seller_listings(1, database=":memory:", client=Client())
    entry = result.entries[0]
    assert entry.state == "EBAY_RESTRICTION_ACTIVE"
    assert entry.restriction_substatus == "correctable"


def test_active_list_policy_note_alone_marks_listing_restricted(monkeypatch):
    monkeypatch.setattr(audit, "get_shop_connection", lambda *args, **kwargs: SimpleNamespace(account_id=7))
    monkeypatch.setattr(
        audit, "get_shop_listing_routes",
        lambda *args, **kwargs: (EbayListingRoute(1, "123", 7, "EBAY_DE", "trading"),),
    )

    class Client:
        def get_my_ebay_active_listings(self):
            return (EbaySellerListing(
                "123", "sku", "EBAY_DE", "Waffle iron", 1,
                listing_status="Active", policy_text="Product safety policy violation",
            ),)

        def get_administratively_ended_listings(self):
            return ()

    entry = audit.audit_shop_seller_listings(1, database=":memory:", client=Client()).entries[0]

    assert entry.state == "EBAY_RESTRICTION_ACTIVE"
    assert entry.restriction_substatus == "correctable"
    assert entry.policy_text == "Product safety policy violation"


def test_rotating_admin_checks_obey_one_rolling_daily_budget(monkeypatch, tmp_path):
    monkeypatch.delenv("EBAY_LISTING_ADMIN_CHECK_DAILY_LIMIT", raising=False)
    database = tmp_path / "admin-checks.db"
    remote = tuple(
        SimpleNamespace(item_id=str(100000 + index), title=f"Ordinary product {index}")
        for index in range(130)
    )
    now = 1_800_000_000

    first = audit._planned_get_item_checks(1, remote, now=now, database=database)
    assert len(first) == 100
    with sqlite3.connect(database) as conn:
        conn.executemany(
            "INSERT INTO ebayListingAdministrativeChecks VALUES (1, ?, ?, 'ok')",
            [(item_id, now) for item_id in first],
        )

    assert audit._planned_get_item_checks(1, remote, now=now + 60, database=database) == set()


def test_admin_checks_prioritize_listing_missing_from_seller_hub(monkeypatch, tmp_path):
    monkeypatch.setenv("EBAY_LISTING_ADMIN_CHECK_DAILY_LIMIT", "1")
    database = tmp_path / "missing-admin-check.db"
    remote = (
        SimpleNamespace(item_id="111", title="Ordinary active product"),
    )

    planned = audit._planned_get_item_checks(
        1,
        remote,
        missing_item_ids=("999",),
        now=1_800_000_000,
        database=database,
    )

    assert planned == {"999"}


def test_seller_hub_missing_listing_is_confirmed_by_get_item(monkeypatch):
    monkeypatch.setattr(
        audit, "get_shop_connection", lambda *args, **kwargs: SimpleNamespace(account_id=7)
    )
    monkeypatch.setattr(
        audit,
        "get_shop_listing_routes",
        lambda *args, **kwargs: (EbayListingRoute(1, "999", 7, "EBAY_FR", "trading"),),
    )

    class Client:
        def get_my_ebay_active_listings(self):
            return ()

        def get_administratively_ended_listings(self):
            return ()

        def get_listing_administrative_status(self, ebay_id):
            assert ebay_id == "999"
            return SimpleNamespace(
                admin_ended=False,
                listing_on_hold=False,
                listing_status="Completed",
                policy_id="",
                policy_text="",
                marketplace_id="EBAY_FR",
                sku="SKU-999",
            )

    result = audit.audit_shop_seller_listings(1, database=":memory:", client=Client())

    assert [(entry.ebay_id, entry.state) for entry in result.entries] == [
        ("999", "ended_or_missing")
    ]


def test_api_audit_is_persisted_in_unified_repository(monkeypatch, tmp_path):
    database = tmp_path / "audit.db"
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE shops (id INTEGER PRIMARY KEY);
            CREATE TABLE listings (shopId INTEGER, productId INTEGER, ebayId TEXT);
            INSERT INTO shops VALUES (1);
            INSERT INTO listings VALUES (1, 42, '111');
            """
        )
    monkeypatch.setattr(
        audit,
        "get_shop_connection",
        lambda *args, **kwargs: SimpleNamespace(account_id=7),
    )
    result = audit.SellerListingAudit(
        1,
        2,
        (
            audit.SellerListingAuditEntry(
                "111", "EBAY_FR", "SKU-1", "trading", "known",
                "Known", 3, "29.90", "EUR", "FIXED_PRICE", "123", "Lampes",
            ),
            audit.SellerListingAuditEntry(
                "222", "EBAY_DE", "SKU-2", "unknown", "new", "New", 1
            ),
            audit.SellerListingAuditEntry(
                "333", "EBAY_GB", "", "trading", "ended_or_missing"
            ),
            audit.SellerListingAuditEntry(
                "444", "EBAY_DE", "", "trading", "EBAY_RESTRICTION_ACTIVE",
                restriction_substatus="removed",
            ),
            audit.SellerListingAuditEntry(
                "555", "EBAY_FR", "", "trading", "EBAY_RESTRICTION_ACTIVE",
                restriction_substatus="correctable",
            ),
        ),
    )

    persisted = audit.persist_seller_listing_audit(
        result, observed_at=int(time.time()), database=database
    )

    assert len(persisted) == 5
    known = get_discovered_listing(1, "111", database=database)
    assert known.product_id == 42
    assert known.link_status == "linked"
    assert known.seen_via_api is True
    assert known.current_price == "29.90"
    assert known.ebay_account_id == 7
    assert get_discovered_listing(1, "222", database=database).link_status == "untracked"
    removed = get_discovered_listing(1, "444", database=database)
    assert removed is not None
    assert removed.remote_state == "ended"
    correctable = get_discovered_listing(1, "555", database=database)
    assert correctable is not None
    assert correctable.remote_state == "active"
    correctable_protection = get_listing_protection(1, "555", database=database)
    assert correctable_protection is not None
    assert correctable_protection.reason == POLICY_VIOLATION
    protection = get_listing_protection(1, "444", database=database)
    assert protection is not None
    assert protection.reason == POLICY_VIOLATION
    assert get_discovered_listing(1, "333", database=database) is None
    assert get_discovered_listing(1, "444", database=database) is not None
    assert get_listing_protection(1, "333", database=database).reason == REMOTE_ENDED
    assert get_listing_protection(1, "444", database=database).reason == POLICY_VIOLATION
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT action FROM ebayActivityEvents WHERE subjectId IN ('333','444') ORDER BY id"
        ).fetchall() == [
            ("ended_listing_references_purged",),
            ("policy_product_identity_unresolved",),
            ("listing_policy_violation_detected",),
        ]


def test_enrollment_audit_keeps_ended_candidates_for_operator_review(monkeypatch, tmp_path):
    database = tmp_path / "enrollment-audit.db"
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE shops (id INTEGER PRIMARY KEY);
            CREATE TABLE listings (shopId INTEGER, productId INTEGER, ebayId TEXT);
            INSERT INTO shops VALUES (1);
            INSERT INTO listings VALUES (1, 42, '333');
            """
        )
    monkeypatch.setattr(
        audit,
        "get_shop_connection",
        lambda *args, **kwargs: SimpleNamespace(account_id=7),
    )
    result = audit.SellerListingAudit(
        1,
        0,
        (audit.SellerListingAuditEntry(
            "333", "EBAY_GB", "", "trading", "ended_or_missing"
        ),),
    )

    persisted = audit.persist_seller_listing_audit(
        result,
        observed_at=int(time.time()),
        purge_ended=False,
        database=database,
    )

    assert persisted[0]["candidateState"] == "ended_or_missing"
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT productId FROM listings WHERE shopId=1 AND ebayId='333'"
        ).fetchone() == (42,)
        assert conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE name='ebayListingProtections'"
        ).fetchone() == (0,)


def test_audit_promotes_only_api_confirmed_admin_ended_listing_to_policy_violation(monkeypatch):
    monkeypatch.setattr(
        audit, "get_shop_connection", lambda *args, **kwargs: SimpleNamespace(account_id=7)
    )
    monkeypatch.setattr(
        audit,
        "get_shop_listing_routes",
        lambda *args, **kwargs: (EbayListingRoute(1, "444", 7, "EBAY_DE", "trading"),),
    )

    class Client:
        def get_active_listings(self):
            return ()

        def get_listing_administrative_status(self, ebay_id):
            assert ebay_id == "444"
            return SimpleNamespace(
                admin_ended=True,
                listing_on_hold=False,
                listing_status="Ended",
                policy_id="12345",
                policy_text="Product safety policy",
            )

    result = audit.audit_shop_seller_listings(1, database=":memory:", client=Client())
    assert result.entries[0].state == "EBAY_RESTRICTION_ACTIVE"
    assert result.entries[0].restriction_substatus == "removed"
    assert result.entries[0].policy_id == "12345"


def test_audit_includes_admin_ended_listings_absent_from_local_routes(monkeypatch):
    monkeypatch.setattr(
        audit, "get_shop_connection", lambda *args, **kwargs: SimpleNamespace(account_id=7)
    )
    monkeypatch.setattr(audit, "get_shop_listing_routes", lambda *args, **kwargs: ())

    class Client:
        def get_active_listings(self):
            return ()

        def get_administratively_ended_listings(self):
            return (
                SimpleNamespace(
                    item_id="395678371744",
                    admin_ended=True,
                    listing_on_hold=True,
                    listing_status="Active",
                    policy_id="",
                    policy_text="Pesticides policy",
                    title="VEVOR sprayer",
                    sku="PVU1",
                    marketplace_id="EBAY_FR",
                    image_url="https://i.ebayimg.com/x.jpg",
                ),
            )

    result = audit.audit_shop_seller_listings(1, database=":memory:", client=Client())

    assert len(result.entries) == 1
    entry = result.entries[0]
    assert entry.ebay_id == "395678371744"
    assert entry.state == "EBAY_RESTRICTION_ACTIVE"
    assert entry.title == "VEVOR sprayer"
    assert entry.marketplace_id == "EBAY_FR"
    assert entry.image_url == "https://i.ebayimg.com/x.jpg"


def test_audit_recovers_published_inventory_route_after_operational_cleanup(monkeypatch, tmp_path):
    database = tmp_path / "pending-restriction.db"
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE ebayListingDrafts (
                id INTEGER PRIMARY KEY, shopId INTEGER NOT NULL
            );
            CREATE TABLE ebayPendingReviewOffers (
                listingDraftId INTEGER PRIMARY KEY,
                ebayAccountId INTEGER NOT NULL,
                marketplaceId TEXT NOT NULL,
                sku TEXT NOT NULL,
                offerId TEXT,
                listingId TEXT,
                status TEXT NOT NULL
            );
            CREATE TABLE ebayListingHistory (
                shopId INTEGER NOT NULL, ebayId TEXT NOT NULL, state TEXT NOT NULL
            );
            INSERT INTO ebayListingDrafts VALUES (77, 1);
            INSERT INTO ebayPendingReviewOffers VALUES (
                77, 7, 'EBAY_DE', 'durable-sku', 'offer-77', '398363207046',
                'PUBLISHED_LIVE'
            );
            """
        )
    monkeypatch.setattr(
        audit, "get_shop_connection", lambda *args, **kwargs: SimpleNamespace(account_id=7)
    )
    monkeypatch.setattr(audit, "get_shop_listing_routes", lambda *args, **kwargs: ())

    class Client:
        def get_active_listings(self):
            return ()

        def get_listing_administrative_status(self, ebay_id):
            assert ebay_id == "398363207046"
            return SimpleNamespace(
                admin_ended=True,
                listing_on_hold=True,
                listing_status="Completed",
                policy_id="",
                policy_text="Product safety policy",
            )

    result = audit.audit_shop_seller_listings(1, database=database, client=Client())

    assert len(result.entries) == 1
    assert result.entries[0].ebay_id == "398363207046"
    assert result.entries[0].sku == "durable-sku"
    assert result.entries[0].api_model == "inventory"
    assert result.entries[0].state == "EBAY_RESTRICTION_ACTIVE"


def test_audit_does_not_prune_unconfirmed_missing_discovery(monkeypatch, tmp_path):
    database = tmp_path / "deleted-untracked.db"
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE shops (id INTEGER PRIMARY KEY);
            CREATE TABLE listings (shopId INTEGER, productId INTEGER, ebayId TEXT);
            CREATE TABLE ebayDiscoveredListings (
                shopId INTEGER, ebayId TEXT, marketplaceId TEXT, ebayAccountId INTEGER,
                title TEXT DEFAULT '', sku TEXT DEFAULT '', availableQuantity INTEGER,
                listingFormat TEXT DEFAULT '', currency TEXT DEFAULT '', currentPrice TEXT,
                categoryName TEXT DEFAULT '', categoryId TEXT DEFAULT '', apiModel TEXT DEFAULT 'unknown',
                remoteState TEXT DEFAULT 'active', productId INTEGER, linkStatus TEXT DEFAULT 'untracked',
                seenViaApi INTEGER DEFAULT 1, seenViaCsv INTEGER DEFAULT 0,
                lastSeenApiAt INTEGER, lastSeenCsvAt INTEGER, rawApiJson TEXT,
                rawCsvJson TEXT, conflictJson TEXT, created INTEGER DEFAULT 1, updated INTEGER DEFAULT 1,
                PRIMARY KEY (shopId, ebayId)
            );
            INSERT INTO shops VALUES (1);
            INSERT INTO ebayDiscoveredListings (
                shopId, ebayId, marketplaceId, ebayAccountId, title, apiModel, remoteState, linkStatus
            ) VALUES (1, '999', 'EBAY_DE', 7, 'Deleted duplicate', 'unknown', 'active', 'untracked');
            """
        )
    monkeypatch.setattr(
        audit, "get_shop_connection", lambda *args, **kwargs: SimpleNamespace(account_id=7)
    )
    monkeypatch.setattr(audit, "get_shop_listing_routes", lambda *args, **kwargs: ())

    class Client:
        def get_active_listings(self):
            return ()

    result = audit.audit_shop_seller_listings(1, database=database, client=Client())
    assert [(entry.ebay_id, entry.state) for entry in result.entries] == [
        ("999", "missing_unconfirmed")
    ]

    audit.persist_seller_listing_audit(result, observed_at=int(time.time()), database=database)
    assert audit.prune_missing_untracked_listings(result, database=database) == 0
    assert get_discovered_listing(1, "999", database=database) is not None
    assert get_listing_protection(1, "999", database=database) is None


def test_audit_keeps_listing_when_get_item_confirms_it_is_active(monkeypatch):
    monkeypatch.setattr(
        audit, "get_shop_connection", lambda *args, **kwargs: SimpleNamespace(account_id=7)
    )
    monkeypatch.setattr(
        audit,
        "get_shop_listing_routes",
        lambda *args, **kwargs: (EbayListingRoute(1, "444", 7, "EBAY_DE", "trading"),),
    )

    class Client:
        def get_active_listings(self):
            return ()

        def get_listing_administrative_status(self, ebay_id):
            return SimpleNamespace(
                admin_ended=False, listing_on_hold=False, listing_status="Active",
                policy_id="", policy_text="", marketplace_id="EBAY_DE", sku="SKU-444",
            )

    result = audit.audit_shop_seller_listings(1, database=":memory:", client=Client())
    assert result.entries[0].state == "known"
    assert result.entries[0].administrative_checked is True


def test_audit_keeps_listing_when_get_item_confirmation_fails(monkeypatch):
    monkeypatch.setattr(
        audit, "get_shop_connection", lambda *args, **kwargs: SimpleNamespace(account_id=7)
    )
    monkeypatch.setattr(
        audit,
        "get_shop_listing_routes",
        lambda *args, **kwargs: (EbayListingRoute(1, "444", 7, "EBAY_DE", "trading"),),
    )

    class Client:
        def get_active_listings(self):
            return ()

        def get_listing_administrative_status(self, ebay_id):
            raise EbayApiError("temporary GetItem failure")

    result = audit.audit_shop_seller_listings(1, database=":memory:", client=Client())
    assert result.entries[0].state == "missing_unconfirmed"
