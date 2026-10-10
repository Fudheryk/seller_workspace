from decimal import Decimal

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


def test_action_wrappers_export_main_entrypoint():
    assert callable(SEA.main)
    assert callable(SRCA.main)
    assert callable(SRPA.main)
