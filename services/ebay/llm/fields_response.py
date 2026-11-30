from __future__ import annotations

from projects.seller_workspace.services.ebay.listing.description_engine import (
    with_supplier_owned_description,
)
from projects.seller_workspace.services.ebay.listing.models import (
    ListingContractError,
    ListingPreparationRequest,
    ListingProposal,
    parse_listing_proposal,
)


CORE_FIELDS_KEYS = frozenset({"title", "aspects"})
LEGACY_FIELDS_KEYS = frozenset(
    {"title", "description", "aspects", "images", "primary_image"}
)


def parse_listing_fields_response(
    payload: dict,
    request: ListingPreparationRequest,
) -> ListingProposal:
    """Parse the light fields contract and restore server-owned content.

    New captures and advanced regenerations accept both the minimal response
    and the previous five-field response so an operator can still paste a
    result produced by an older extension. Legacy copy/media is ignored.
    """

    keys = frozenset(payload)
    if keys in {CORE_FIELDS_KEYS, LEGACY_FIELDS_KEYS}:
        expanded = {
            "title": payload.get("title"),
            "description": "",
            "aspects": payload.get("aspects"),
            "images": list(request.source.images),
            "primary_image": request.source.images[0] if request.source.images else "",
        }
    else:
        raise ListingContractError(
            "FIELDS response must contain exactly title and aspects"
        )
    return with_supplier_owned_description(
        parse_listing_proposal(expanded),
        request.source,
    )
