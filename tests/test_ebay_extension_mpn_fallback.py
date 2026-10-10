from types import SimpleNamespace

import pytest

from projects.seller_workspace.services.ebay.listing import assisted_chat_api as api
from projects.seller_workspace.services.ebay.listing.aspect_completion import MissingRequiredAspectsError


def test_extension_uses_localized_unavailable_value_when_only_mpn_is_missing(monkeypatch):
    resolved = SimpleNamespace(draft_id=844, marketplace_id="EBAY_DE")
    calls = []

    monkeypatch.setattr(api, "_resolve_extension_draft", lambda draft_id, shop_id: resolved)
    monkeypatch.setattr(api, "_taxonomy", lambda: object())
    monkeypatch.setattr(api, "_database", lambda: "test.db")

    def validate(draft_id, shop_id, taxonomy, **options):
        calls.append((draft_id, shop_id, options))
        if len(calls) == 1:
            raise MissingRequiredAspectsError([{"name": "Herstellernummer"}])
        return "accepted"

    monkeypatch.setattr(api, "validate_and_accept_listing_draft", validate)

    result = api._validate_and_accept_extension_draft(404, 1, allow_mpn_fallback=True)

    assert result == "accepted"
    assert calls[1][2]["operator_aspects"] == [
        {"name": "Herstellernummer", "value": "Nicht zutreffend"}
    ]


def test_extension_does_not_hide_other_missing_required_aspects(monkeypatch):
    resolved = SimpleNamespace(draft_id=844, marketplace_id="EBAY_DE")
    monkeypatch.setattr(api, "_resolve_extension_draft", lambda draft_id, shop_id: resolved)
    monkeypatch.setattr(api, "_taxonomy", lambda: object())
    monkeypatch.setattr(api, "_database", lambda: "test.db")

    def validate(*args, **kwargs):
        raise MissingRequiredAspectsError(
            [{"name": "Herstellernummer"}, {"name": "Farbe"}]
        )

    monkeypatch.setattr(api, "validate_and_accept_listing_draft", validate)

    with pytest.raises(MissingRequiredAspectsError):
        api._validate_and_accept_extension_draft(404, 1, allow_mpn_fallback=True)
