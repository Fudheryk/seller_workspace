import pytest

import projects.seller_workspace.sheets.connection as SC


def test_spreadsheet_connection_is_unconditionally_disabled():
    with pytest.raises(SC.LegacySpreadsheetIntegrationDisabled, match="retired"):
        SC.connect_spreadsheet("credentials", 1)


def test_spreadsheet_guard_does_not_import_gspread():
    assert "gspread" not in vars(SC)
