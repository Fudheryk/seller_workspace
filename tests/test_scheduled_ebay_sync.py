import projects.seller_workspace.scripts.maintenance.scheduled_ebay_sync as SES


def test_scheduled_sync_rejects_retired_sheet_workflow():
    assert SES.run_scheduled_sync(11) == 2


def test_scheduled_sync_never_reads_a_sheet_token(monkeypatch):
    assert "get_shop_token" not in vars(SES)
