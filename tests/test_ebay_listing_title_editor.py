import pytest

from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing.title_editor import (
    normalize_inline_listing_title,
)


def test_inline_title_normalizes_spaces_and_accepts_useful_units():
    title = normalize_inline_listing_title(
        "  VEVOR   Chauffage diesel 8 kW 12/24 V écran LCD camion 15-20 m²  "
    )

    assert title == "VEVOR Chauffage diesel 8 kW 12/24 V écran LCD camion 15-20 m²"


@pytest.mark.parametrize(
    "title, message",
    (
        ("Titre trop court", "at least 60"),
        ("A" * 81, "at most 80"),
        ("VEVOR Produit professionnel avec accessoires complets ! modèle robuste 2026", "special characters"),
        ("VEVOR Produit professionnel avec accessoires complets modèle robuste 😀 2026", "emoji"),
    ),
)
def test_inline_title_rejects_invalid_values(title, message):
    with pytest.raises(ListingContractError, match=message):
        normalize_inline_listing_title(title)
