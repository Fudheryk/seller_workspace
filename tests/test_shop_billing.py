from decimal import Decimal
import sqlite3

import projects.seller_workspace.shop.billing as SB
import projects.seller_workspace.shop.export_action as SEA
import projects.seller_workspace.shop.refresh_catalogs_action as SRCA
import projects.seller_workspace.shop.refresh_products_action as SRPA


def test_calculate_monthly_ttc_uses_conversion_fee_for_non_eur():
    assert SB.calculate_monthly_ttc(200, "GBP") == Decimal("14.40")


def test_calculate_monthly_ttc_skips_conversion_fee_for_eur():
    assert SB.calculate_monthly_ttc(200, "EUR") == Decimal("13.20")


def test_get_shop_billing_label_formats_amount(monkeypatch):
    monkeypatch.setattr(SB, "get_shop_plan_limit", lambda _shop_id: 400)
    assert SB.get_shop_billing_label(11, "GBP") == "27.60 GBP"


def test_fetch_shop_plan_limit_uses_next_configured_tier_across_a_gap():
    with sqlite3.connect(":memory:") as conn:
        conn.executescript(
            """
            CREATE TABLE listings (shopId INTEGER);
            CREATE TABLE listingCounters (id INTEGER, shopId INTEGER, count INTEGER, updated INTEGER);
            CREATE TABLE features (id INTEGER, functionName TEXT);
            CREATE TABLE prices (featureId INTEGER, min INTEGER, max INTEGER);
            CREATE TABLE shopFeatures (shopId INTEGER, featureId INTEGER, start INTEGER, end INTEGER);
            INSERT INTO features VALUES (4, 'access');
            INSERT INTO prices VALUES (4, 1001, 1200), (4, 1401, 1600);
            INSERT INTO shopFeatures VALUES (1, 4, 1, 2147483647);
            """
        )
        conn.executemany("INSERT INTO listings VALUES (1)", [() for _ in range(1253)])
        assert SB.fetch_shop_plan_limit(conn.cursor(), 1) == 1600


def test_extended_subscription_tiers_have_a_billable_amount():
    assert SB.calculate_monthly_ttc(1600, "EUR") == Decimal("105.60")


def test_action_wrappers_export_main_entrypoint():
    assert callable(SEA.main)
    assert callable(SRCA.main)
    assert callable(SRPA.main)
