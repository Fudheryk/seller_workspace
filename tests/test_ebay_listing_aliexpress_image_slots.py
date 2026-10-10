from projects.seller_workspace.services.ebay.listing.models import (
    CanonicalProduct,
    CategoryCandidate,
    ListingPreparationRequest,
    ListingProposal,
)
from projects.seller_workspace.services.ebay.listing.validator import validate_listing_proposal


def test_aliexpress_template_accepts_llm_image_placement_tokens():
    images = ("https://ae-pic-a1.aliexpress-media.com/kf/product.jpg",)
    request = ListingPreparationRequest(
        "EBAY_DE",
        CanonicalProduct("aliexpress", "1005001", None, "Trainer", "Leise", {}, images),
        CategoryCandidate("58102", "Heimtrainer", ("Sport", "Heimtrainer"), True),
        (),
        description_template="aliexpress_homelinetool_v1",
    )
    proposal = ListingProposal(
        "MERACH Heimtrainer",
        "Leises Training.\n{{IMAGE:1}}\nMagnetischer Widerstand.",
        (),
        images,
        images[0],
    )

    validate_listing_proposal(request, proposal)
