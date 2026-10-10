import importlib.util
from pathlib import Path
from types import SimpleNamespace


SCRIPT = Path(__file__).resolve().parents[3] / "projects/seller_workspace/scripts/maintenance/manage_ebay_seller_onboarding.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("manage_ebay_seller_onboarding_cli", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_status_forwards_explicit_marketplace(monkeypatch, capsys):
    module = _load_module()
    calls = []
    connection = SimpleNamespace(scopes="scopes")
    client = object()
    monkeypatch.setattr(
        module,
        "_connection",
        lambda shop_id, database, marketplace: (
            calls.append((shop_id, database, marketplace)) or
            (connection, marketplace, client)
        ),
    )
    onboarding = SimpleNamespace(
        may_read_or_create_policies=False,
        oauth_scopes_ok=True,
        to_dict=lambda: {"oauth_scopes_ok": True},
    )
    monkeypatch.setattr(module, "inspect_onboarding", lambda *args: onboarding)
    args = module.parser().parse_args([
        "status", "--shop-id", "1", "--marketplace", "EBAY_DE",
    ])

    assert module.run(args) == 0
    assert calls and calls[0][2] == "EBAY_DE"
    assert '"marketplace_id": "EBAY_DE"' in capsys.readouterr().out
