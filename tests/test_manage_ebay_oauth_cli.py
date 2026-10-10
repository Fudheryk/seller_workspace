import importlib.util
from pathlib import Path
from types import SimpleNamespace


SCRIPT = Path(__file__).resolve().parents[3] / "projects/seller_workspace/scripts/maintenance/manage_ebay_oauth.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("manage_ebay_oauth_cli", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_existing_connected_shop_can_schedule_discovery_without_activation(monkeypatch, capsys):
    module = _load_module()
    monkeypatch.setattr(module, "get_shop_connection", lambda shop_id: SimpleNamespace())
    monkeypatch.setattr(
        module,
        "schedule_shop_enrollment_discovery",
        lambda shop_id: SimpleNamespace(status="pending", next_attempt_at=1000),
    )

    assert module.main(["schedule-discovery", "--shop-id", "1"]) == 0
    output = capsys.readouterr().out
    assert "discovery scheduled" in output
    assert "CSV/API update mode was not changed" in output


def test_activate_checks_no_api_migration_guard(monkeypatch):
    module = _load_module()
    calls = []
    monkeypatch.setattr(
        module, "ensure_api_activation_allowed", lambda shop_id: calls.append(shop_id)
    )
    monkeypatch.setattr(
        module, "configure_shop_api", lambda *args: calls.append(args)
    )
    assert module.activate_api(1, 1, False, "ENABLE-1") == 0
    assert calls[0] == 1
    assert calls[1] == (1, True, "api", 1, False)
