import projects.seller_workspace.scripts.maintenance.refresh_active_shop_sheets as refresh_command


def test_active_shop_sheet_refresh_is_disabled(capsys):
    assert refresh_command.refresh_active_shop_sheets() == 0
    assert refresh_command.refresh_active_shop_sheets(11) == 0
    assert "disabled" in capsys.readouterr().out.lower()
