import projects.seller_workspace.shop.generate_links_action as GLA


def _quiet_console(monkeypatch):
    monkeypatch.setattr(GLA, "console", lambda *args, **kwargs: None)


def test_main_loads_tokens_and_runs_action(monkeypatch):
    _quiet_console(monkeypatch)
    calls = []

    monkeypatch.setattr(GLA.AE, "load_tokens", lambda: ("access", "refresh"))
    monkeypatch.setattr(GLA, "run_generate_links", lambda token, test: calls.append((token, test)) or 0)

    assert GLA.main(["--token", "SHOP", "--test"]) == 0
    assert GLA.AE.ACCESS_TOKEN == "access"
    assert GLA.AE.REFRESH_TOKEN == "refresh"
    assert calls == [("SHOP", True)]


def test_main_returns_error_when_aliexpress_tokens_fail(monkeypatch):
    _quiet_console(monkeypatch)

    def fail():
        raise RuntimeError("boom")

    monkeypatch.setattr(GLA.AE, "load_tokens", fail)
    monkeypatch.setattr(GLA, "run_generate_links", lambda *args: 0)

    assert GLA.main(["--token", "SHOP"]) == 1


def test_run_generate_links_rejects_invalid_shop_token(monkeypatch):
    _quiet_console(monkeypatch)
    monkeypatch.setattr(GLA, "is_valid_token_shop", lambda token: False)

    assert GLA.run_generate_links("BAD") == 1


def test_run_generate_links_rejects_unknown_shop(monkeypatch):
    _quiet_console(monkeypatch)
    monkeypatch.setattr(GLA, "is_valid_token_shop", lambda token: True)
    monkeypatch.setattr(GLA, "get_shop_from_token", lambda token: None)

    assert GLA.run_generate_links("SHOP") == 1


def test_run_generate_links_stops_when_lock_exists(monkeypatch):
    _quiet_console(monkeypatch)
    monkeypatch.setattr(GLA, "is_valid_token_shop", lambda token: True)
    monkeypatch.setattr(GLA, "get_shop_from_token", lambda token: 7)
    monkeypatch.setattr(GLA.LLW, "check_existing_lock", lambda lock, shop_id: True)

    assert GLA.run_generate_links("SHOP") == 0


def test_run_generate_links_releases_lock_for_inactive_shop(monkeypatch):
    _quiet_console(monkeypatch)
    calls = []
    monkeypatch.setattr(GLA, "is_valid_token_shop", lambda token: True)
    monkeypatch.setattr(GLA, "get_shop_from_token", lambda token: 7)
    monkeypatch.setattr(GLA.LLW, "check_existing_lock", lambda lock, shop_id: False)
    monkeypatch.setattr(GLA.LLW, "create_lock", lambda lock, status, shop_id: True)
    monkeypatch.setattr(GLA.LLW, "remove_lock", lambda lock, shop_id: calls.append((lock, shop_id)))
    monkeypatch.setattr(GLA, "is_active_shop", lambda shop_id: False)

    assert GLA.run_generate_links("SHOP") == 0
    assert calls == [(GLA.LLW.LOCK_SHOP_GENERATE_LINKS, 7)]


def test_run_generate_links_returns_error_when_sheet_connection_fails(monkeypatch):
    _quiet_console(monkeypatch)
    calls = []
    monkeypatch.setattr(GLA, "is_valid_token_shop", lambda token: True)
    monkeypatch.setattr(GLA, "get_shop_from_token", lambda token: 7)
    monkeypatch.setattr(GLA.LLW, "check_existing_lock", lambda lock, shop_id: False)
    monkeypatch.setattr(GLA.LLW, "create_lock", lambda lock, status, shop_id: True)
    monkeypatch.setattr(GLA.LLW, "remove_lock", lambda lock, shop_id: calls.append((lock, shop_id)))
    monkeypatch.setattr(GLA, "is_active_shop", lambda shop_id: True)
    monkeypatch.setattr(GLA, "get_shop_credentials", lambda shop_id: "creds")
    monkeypatch.setattr(GLA, "connect_spreadsheet", lambda creds, shop_id: None)

    assert GLA.run_generate_links("SHOP") == 1
    assert calls == [(GLA.LLW.LOCK_SHOP_GENERATE_LINKS, 7)]


def test_run_generate_links_updates_generated_urls(monkeypatch):
    _quiet_console(monkeypatch)
    calls = []
    monkeypatch.setattr(GLA, "is_valid_token_shop", lambda token: True)
    monkeypatch.setattr(GLA, "get_shop_from_token", lambda token: 7)
    monkeypatch.setattr(GLA.LLW, "check_existing_lock", lambda lock, shop_id: False)
    monkeypatch.setattr(GLA.LLW, "create_lock", lambda lock, status, shop_id: True)
    monkeypatch.setattr(GLA.LLW, "remove_lock", lambda lock, shop_id: calls.append(("remove", lock, shop_id)))
    monkeypatch.setattr(GLA, "is_active_shop", lambda shop_id: True)
    monkeypatch.setattr(GLA, "get_shop_credentials", lambda shop_id: "creds")
    monkeypatch.setattr(GLA, "connect_spreadsheet", lambda creds, shop_id: "spreadsheet")
    monkeypatch.setattr(GLA, "fetch_shop_generate_links_sheet", lambda spreadsheet: ["row"])
    monkeypatch.setattr(
        GLA,
        "fetch_shop_parameters_sheet",
        lambda spreadsheet: {
            "currency_code": "GBP",
            "shipping_country": "GB",
            "aliexpress_lang": "en",
        },
    )
    monkeypatch.setattr(
        GLA,
        "generate_AE_product_urls",
        lambda rows, currency, country, lang: calls.append(("generate", rows, currency, country, lang)) or ["url"],
    )
    monkeypatch.setattr(
        GLA,
        "update_shop_generate_links_sheet",
        lambda spreadsheet, urls: calls.append(("update", spreadsheet, urls)),
    )

    assert GLA.run_generate_links("SHOP") == 0
    assert calls == [
        ("generate", ["row"], "GBP", "GB", "en"),
        ("update", "spreadsheet", ["url"]),
        ("remove", GLA.LLW.LOCK_SHOP_GENERATE_LINKS, 7),
    ]
