import projects.seller_workspace.shop.action_context as AC


def _quiet_console(monkeypatch):
    monkeypatch.setattr(AC, "console", lambda *args, **kwargs: None)


def test_run_shop_spreadsheet_action_rejects_invalid_token(monkeypatch):
    _quiet_console(monkeypatch)
    monkeypatch.setattr(AC, "is_valid_token_shop", lambda token: False)

    assert AC.run_shop_spreadsheet_action("BAD", lambda *_: 0) == 1


def test_run_shop_spreadsheet_action_rejects_unknown_shop(monkeypatch):
    _quiet_console(monkeypatch)
    monkeypatch.setattr(AC, "is_valid_token_shop", lambda token: True)
    monkeypatch.setattr(AC, "get_shop_from_token", lambda token: None)

    assert AC.run_shop_spreadsheet_action("SHOP", lambda *_: 0) == 1


def test_run_shop_spreadsheet_action_stops_when_locked(monkeypatch):
    _quiet_console(monkeypatch)
    monkeypatch.setattr(AC, "is_valid_token_shop", lambda token: True)
    monkeypatch.setattr(AC, "get_shop_from_token", lambda token: 7)
    monkeypatch.setattr(AC.LLW, "check_existing_lock", lambda lock, shop_id: True)

    assert AC.run_shop_spreadsheet_action("SHOP", lambda *_: 1) == 0


def test_run_shop_spreadsheet_action_releases_lock_for_inactive_shop(monkeypatch):
    _quiet_console(monkeypatch)
    calls = []
    monkeypatch.setattr(AC, "is_valid_token_shop", lambda token: True)
    monkeypatch.setattr(AC, "get_shop_from_token", lambda token: 7)
    monkeypatch.setattr(AC.LLW, "check_existing_lock", lambda lock, shop_id: False)
    monkeypatch.setattr(AC.LLW, "create_lock", lambda lock, status, shop_id: True)
    monkeypatch.setattr(AC.LLW, "remove_lock", lambda lock, shop_id: calls.append((lock, shop_id)))
    monkeypatch.setattr(AC, "is_active_shop", lambda shop_id: False)

    assert AC.run_shop_spreadsheet_action("SHOP", lambda *_: 1) == 0
    assert calls == [(AC.LLW.LOCK_SHOP_SCRAP, 7)]


def test_run_shop_spreadsheet_action_handles_missing_spreadsheet(monkeypatch):
    _quiet_console(monkeypatch)
    calls = []
    monkeypatch.setattr(AC, "is_valid_token_shop", lambda token: True)
    monkeypatch.setattr(AC, "get_shop_from_token", lambda token: 7)
    monkeypatch.setattr(AC.LLW, "check_existing_lock", lambda lock, shop_id: False)
    monkeypatch.setattr(AC.LLW, "create_lock", lambda lock, status, shop_id: True)
    monkeypatch.setattr(AC.LLW, "remove_lock", lambda lock, shop_id: calls.append((lock, shop_id)))
    monkeypatch.setattr(AC, "is_active_shop", lambda shop_id: True)
    monkeypatch.setattr(AC, "get_shop_credentials", lambda shop_id: "creds")
    monkeypatch.setattr(AC, "connect_spreadsheet", lambda creds, shop_id: None)

    assert AC.run_shop_spreadsheet_action("SHOP", lambda *_: 0) == 1
    assert calls == [(AC.LLW.LOCK_SHOP_SCRAP, 7)]


def test_run_shop_spreadsheet_action_calls_action(monkeypatch):
    _quiet_console(monkeypatch)
    calls = []
    monkeypatch.setattr(AC, "is_valid_token_shop", lambda token: True)
    monkeypatch.setattr(AC, "get_shop_from_token", lambda token: 7)
    monkeypatch.setattr(AC.LLW, "check_existing_lock", lambda lock, shop_id: False)
    monkeypatch.setattr(AC.LLW, "create_lock", lambda lock, status, shop_id: True)
    monkeypatch.setattr(AC.LLW, "remove_lock", lambda lock, shop_id: calls.append(("remove", lock, shop_id)))
    monkeypatch.setattr(AC, "is_active_shop", lambda shop_id: True)
    monkeypatch.setattr(AC, "get_shop_credentials", lambda shop_id: "creds")
    monkeypatch.setattr(AC, "connect_spreadsheet", lambda creds, shop_id: "spreadsheet")

    result = AC.run_shop_spreadsheet_action(
        "SHOP",
        lambda shop_id, spreadsheet: calls.append(("action", shop_id, spreadsheet)) or 42,
    )

    assert result == 42
    assert calls == [
        ("action", 7, "spreadsheet"),
        ("remove", AC.LLW.LOCK_SHOP_SCRAP, 7),
    ]
