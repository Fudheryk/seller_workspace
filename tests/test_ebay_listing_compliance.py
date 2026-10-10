import sqlite3

import pytest

from projects.seller_workspace.services.ebay.listing.compliance import (
    apply_vevor_warranty,
    find_warranty_aspect,
    get_listing_compliance,
    record_compliance_applied,
    resolve_warranty_value,
    save_manual_warranty,
)
from projects.seller_workspace.services.ebay.listing.models import (
    AspectDefinition,
    AspectProposal,
    CanonicalProduct,
    CategoryCandidate,
    ListingPreparationRequest,
    ListingProposal,
)


def definition(name="Garantie fabricant", values=("1 an", "2 ans")):
    return AspectDefinition(name, False, "SELECTION_ONLY", "SINGLE", values)


def test_resolves_localized_allowed_warranty_values():
    assert resolve_warranty_value("EBAY_FR", definition(), 1, "YEAR") == "1 an"
    assert resolve_warranty_value("EBAY_DE", definition("Herstellergarantie", ("1 Jahr",)), 1, "YEAR") == "1 Jahr"
    assert resolve_warranty_value("EBAY_GB", definition("Manufacturer warranty", ("12 Months",)), 1, "YEAR") == "12 Months"


def test_rejects_duration_absent_from_selection_list():
    with pytest.raises(ValueError, match="does not offer"):
        resolve_warranty_value("EBAY_FR", definition(values=("2 ans",)), 1, "YEAR")


def test_vevor_warranty_is_forced_from_taxonomy_metadata():
    request = ListingPreparationRequest(
        "EBAY_FR",
        CanonicalProduct("vevor", "x", None, "Produit", "", {}, ("https://example.test/a.jpg",)),
        CategoryCandidate("1", "Cat", ("Cat",), True),
        (definition(),),
    )
    proposal = ListingProposal(
        "Titre", "Description",
        (AspectProposal("Garantie fabricant", "2 ans", "source"),),
        ("https://example.test/a.jpg",), "https://example.test/a.jpg",
    )
    applied = apply_vevor_warranty(proposal, request)
    assert applied.aspects[0].value == "1 an"
    assert find_warranty_aspect("EBAY_FR", request.aspects).name == "Garantie fabricant"


def test_manual_setting_and_compliance_dates_are_per_listing(tmp_path):
    database = tmp_path / "db.sqlite"
    saved = save_manual_warranty(1, "123", "EBAY_FR", 2, "YEAR", database=database)
    assert saved.warranty_source == "manual"
    assert saved.compliance_applied_at is None
    applied = record_compliance_applied(
        1, "123", "EBAY_FR", duration=2, unit="YEAR", source="manual",
        aspect_name="Garantie fabricant", ebay_value="2 ans",
        location_applied=True, warranty_applied=True, database=database, now=1234,
    )
    assert applied.location_applied_at == 1234
    assert applied.warranty_applied_at == 1234
    assert applied.compliance_applied_at == 1234
    assert get_listing_compliance(1, "123", database=database) == applied


def test_location_only_is_complete_when_no_warranty_is_configured(tmp_path):
    database = tmp_path / "db.sqlite"
    applied = record_compliance_applied(
        1, "456", "EBAY_FR", duration=None, unit=None, source="none",
        location_applied=True, warranty_applied=False, database=database, now=4321,
    )
    assert applied.compliance_applied_at == 4321


def test_optional_unsupported_warranty_does_not_leave_compliance_in_error(tmp_path):
    database = tmp_path / "db.sqlite"
    applied = record_compliance_applied(
        1, "789", "EBAY_DE", duration=1, unit="YEAR", source="vevor",
        location_applied=True, warranty_applied=False, warranty_skipped=True,
        error=None, database=database, now=5000,
    )

    assert applied.compliance_applied_at == 5000
    assert applied.warranty_applied_at is None
    assert applied.last_error is None
