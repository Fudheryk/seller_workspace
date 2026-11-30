from types import SimpleNamespace
import sqlite3

import projects.seller_workspace.services.ebay.listing.seller_resolution as resolution
from projects.seller_workspace.services.ebay.accounts import initialize_ebay_account_tables
from projects.seller_workspace.services.ebay.listing.item_location import MarketplaceItemLocation, save_marketplace_item_location
from projects.seller_workspace.services.ebay.listing.readiness import NamedEbayResource
from projects.seller_workspace.services.ebay.listing.schema import initialize_seller_marketplace_config_schema


def test_existing_marketplace_config_is_lazy_and_does_not_call_ebay(monkeypatch):
    existing = object()
    monkeypatch.setattr(
        resolution, "get_seller_marketplace_config", lambda *args, **kwargs: existing
    )
    monkeypatch.setattr(
        resolution,
        "build_shop_rest_client",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("must stay lazy")),
    )

    assert resolution.resolve_shop_seller_marketplace_config(1, 7, "EBAY_FR") == (
        existing,
        None,
    )


def test_missing_marketplace_config_resolves_equivalent_policies_once(monkeypatch):
    reference = SimpleNamespace(marketplace_id="EBAY_FR")
    source_report = SimpleNamespace(marketplace_id="EBAY_FR")
    target_report = SimpleNamespace(marketplace_id="EBAY_DE")
    inherited = object()
    client = object()
    calls = []
    monkeypatch.setattr(resolution, "get_seller_marketplace_config", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        resolution, "get_enabled_seller_marketplace_configs", lambda *args, **kwargs: (reference,)
    )
    monkeypatch.setattr(resolution, "build_shop_rest_client", lambda *args, **kwargs: client)

    def readiness(shop_id, **kwargs):
        calls.append((shop_id, kwargs))
        return source_report if kwargs["marketplace_id"] == "EBAY_FR" else target_report

    monkeypatch.setattr(resolution, "check_seller_readiness", readiness)
    monkeypatch.setattr(
        resolution,
        "inherit_seller_marketplace_config",
        lambda *args, **kwargs: inherited,
    )

    assert resolution.resolve_shop_seller_marketplace_config(1, 7, "EBAY_DE") == (
        inherited,
        target_report,
    )
    assert [call[1]["marketplace_id"] for call in calls] == ["EBAY_FR", "EBAY_DE"]
    assert all(call[1]["client"] is client for call in calls)


def test_auto_binds_unambiguous_target_account_resources_with_fallback(tmp_path, monkeypatch):
    database = tmp_path / "database.db"
    with sqlite3.connect(database) as conn:
        conn.execute("CREATE TABLE shops (id INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO shops VALUES (15)")
    initialize_ebay_account_tables(str(database))
    initialize_seller_marketplace_config_schema(database=database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            """INSERT INTO ebayAccounts (
                id, environment, identityHash, refreshTokenEncrypted, scopes
            ) VALUES (3, 'production', 'target', 'token', 'scope')"""
        )
        conn.execute(
            """INSERT INTO shopEbayAccounts (
                shopId, ebayAccountId, marketplaceId, siteId, enabled, updateMode,
                maxUpdatesPerRun, maxPriceChangePercent, allowZeroQuantity
            ) VALUES (15, 3, 'EBAY_FR', 71, 0, 'dry_run', 1, 20, 0)"""
        )
    save_marketplace_item_location(
        MarketplaceItemLocation(
            3, "EBAY_FR", "w3line_3_ebay_fr", "France", "1 rue Test",
            "Paris", "75001", "FR", last_synced_at=100,
        ),
        database=database,
    )
    resource = lambda resource_id, name, **details: NamedEbayResource(
        resource_id, name, details=details
    )
    report = SimpleNamespace(
        ready=True,
        payment_policies=(resource("pay-target", "Payment"),),
        fulfillment_policies=(resource("ship-target", "Shipping"),),
        return_policies=(
            resource("return-buyer", "Buyer return", returnShippingCostPayer="BUYER"),
            resource("return-seller", "Seller return", returnShippingCostPayer="SELLER"),
        ),
        inventory_locations=(
            NamedEbayResource("w3line_3_ebay_fr", "France", status="ENABLED"),
        ),
    )

    saved = resolution.auto_bind_existing_shop_marketplace_resources(
        15, "EBAY_FR", database=database, readiness=report,
    )

    assert saved.payment_policy_id == "pay-target"
    assert saved.fulfillment_policy_id == "ship-target"
    assert saved.return_policy_id == "return-buyer"
    assert saved.fallback_return_policy_id == "return-seller"
    assert saved.inventory_location_key == "w3line_3_ebay_fr"
    assert saved.enabled is True
    assert resolution.auto_bind_existing_shop_marketplace_resources(
        15, "EBAY_FR", database=database, readiness=report,
    ) is None


def test_provisions_missing_target_policies_from_same_owner_template(monkeypatch):
    connection = SimpleNamespace(account_id=3)
    location = SimpleNamespace(merchant_location_key="w3line_3_ebay_fr")
    source_config = resolution.SellerMarketplaceConfig(
        1, "EBAY_FR", "source-pay", "source-ship", "source-return",
        "source-location", True, "source-fallback",
    )
    source = resolution.SharedSellerPolicyTemplate(1, source_config)
    category_types = [{"name": "ALL_EXCLUDING_MOTORS_VEHICLES"}]
    resource = lambda resource_id, name, **details: NamedEbayResource(
        resource_id, name, details={"categoryTypes": category_types, **details}
    )
    source_report = SimpleNamespace(
        payment_policies=(resource("source-pay", "Pay"),),
        fulfillment_policies=(resource(
            "source-ship", "Ship",
            handlingTime={"value": 2, "unit": "DAY"},
            shippingOptions=[{
                "optionType": "DOMESTIC", "costType": "FLAT_RATE",
                "shippingServices": [], "rateTableId": "source-only",
                "shippingDiscountProfileId": "source-discount",
            }],
        ),),
        return_policies=(
            resource("source-return", "Buyer", returnsAccepted=False),
            resource("source-fallback", "Seller", returnsAccepted=False),
        ),
    )
    target_report = SimpleNamespace(
        payment_policies=(), fulfillment_policies=(), return_policies=(),
    )
    monkeypatch.setattr(resolution, "get_shop_connection", lambda *args, **kwargs: connection)
    monkeypatch.setattr(resolution, "get_seller_marketplace_config", lambda *args, **kwargs: None)
    monkeypatch.setattr(resolution, "get_marketplace_item_location", lambda *args, **kwargs: location)
    monkeypatch.setattr(resolution, "find_shared_seller_policy_template", lambda *args, **kwargs: source)
    monkeypatch.setattr(
        resolution,
        "check_seller_readiness",
        lambda shop_id, **kwargs: source_report if shop_id == 1 else target_report,
    )
    saved = []
    monkeypatch.setattr(
        resolution,
        "save_seller_marketplace_config",
        lambda config, **kwargs: saved.append(config) or config,
    )

    class Client:
        def __init__(self):
            self.opted_in = []
            self.created = []

        def get_programs(self, marketplace):
            return ()

        def opt_in_business_policies(self, marketplace):
            self.opted_in.append(marketplace)

        def create_policy(self, policy_type, payload, marketplace):
            self.created.append((policy_type, payload, marketplace))
            return f"target-{policy_type}-{len(self.created)}"

    client = Client()
    result = resolution.provision_shop_marketplace_from_shared_template(
        15, "EBAY_FR", target_client=client,
    )

    assert client.opted_in == ["EBAY_FR"]
    assert [value[0] for value in client.created] == [
        "payment", "fulfillment", "return", "return",
    ]
    assert [value[1]["name"] for value in client.created] == [
        "W3Line EBAY_FR payment", "W3Line EBAY_FR shipping",
        "W3Line EBAY_FR return buyer", "W3Line EBAY_FR return seller",
    ]
    assert "rateTableId" not in client.created[1][1]["shippingOptions"][0]
    assert "shippingDiscountProfileId" not in client.created[1][1]["shippingOptions"][0]
    assert result is saved[0]
    assert result.payment_policy_id == "target-payment-1"
    assert result.fulfillment_policy_id == "target-fulfillment-2"
    assert result.return_policy_id == "target-return-3"
    assert result.fallback_return_policy_id == "target-return-4"
    assert result.inventory_location_key == "w3line_3_ebay_fr"
