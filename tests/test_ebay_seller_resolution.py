from types import SimpleNamespace

import projects.seller_workspace.services.ebay.listing.seller_resolution as resolution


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
