import projects.seller_workspace.scripts.maintenance.scheduled_ebay_sync as SES


def test_scheduled_sync_skips_shop_until_api_is_enabled(monkeypatch):
    monkeypatch.setattr(SES, "is_shop_api_enabled", lambda shop_id: False)
    monkeypatch.setattr(SES, "get_shop_token", lambda shop_id: (_ for _ in ()).throw(AssertionError("not called")))

    assert SES.run_scheduled_sync(11) == 0


def test_scheduled_sync_reuses_existing_export_workflow(monkeypatch):
    calls = []
    monkeypatch.setattr(SES, "is_shop_api_enabled", lambda shop_id: True)
    monkeypatch.setattr(SES, "get_shop_token", lambda shop_id: "shop-token")
    monkeypatch.setattr(SES, "main_generate_export", lambda argv: calls.append(argv) or 0)

    assert SES.run_scheduled_sync(11) == 0
    assert calls == [["--token", "shop-token"]]
