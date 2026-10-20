import projects.seller_workspace.shop.sheet_actions as actions
import pytest


def test_generate_export_rejects_retired_sheet_workflow():
    with pytest.raises(RuntimeError, match="retired"):
        actions.generate_export(11, object())


def test_manual_csv_export_is_independent_from_api_mode(monkeypatch):
    calls = []
    monkeypatch.setattr(actions, "generate_shop_export", lambda shop_id: "export.csv")
    monkeypatch.setattr(actions, "send_export", lambda shop_id, path: calls.append(("email", shop_id, path)))
    monkeypatch.setattr(actions, "delete_file", lambda path: calls.append(("delete", path)))

    assert actions.send_shop_csv_export(11) == 0
    assert calls == [("email", 11, "export.csv"), ("delete", "export.csv")]
