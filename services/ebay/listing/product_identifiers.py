from __future__ import annotations

import re
import unicodedata
from dataclasses import replace

from projects.seller_workspace.services.ebay.listing.models import (
    AspectDefinition,
    AspectProposal,
    ListingPreparationRequest,
    PreparedListingDraft,
)

_SKU_COMPONENT = re.compile(r"[^a-z0-9]+")
MPN_ASPECT_NAMES = {
    "manufacturer part number",
    "numero de piece fabricant",
    "herstellernummer",
    "herstellerartikelnummer",
    "mpn",
}
MPN_FACT_ALIASES = MPN_ASPECT_NAMES | {
    "item model number",
    "model number",
    "part number",
    "hersteller nr",
}
BRAND_ASPECT_NAMES = {
    "brand",
    "brand name",
    "marque",
    "marke",
    "markenname",
}
BRAND_FACT_ALIASES = BRAND_ASPECT_NAMES | {
    "fabricant",
    "hersteller",
    "herstellername",
    "manufacturer",
    "manufacturer name",
}
BRAND_ASPECT_LABELS = {
    "EBAY_FR": "Marque",
    "EBAY_DE": "Marke",
    "EBAY_GB": "Brand",
    "EBAY_US": "Brand",
}
MPN_ASPECT_LABELS = {
    "EBAY_FR": "Numéro de pièce fabricant",
    "EBAY_DE": "Herstellernummer",
    "EBAY_GB": "Manufacturer Part Number",
    "EBAY_US": "Manufacturer Part Number",
}
PRODUCT_IDENTIFIER_UNAVAILABLE = {
    "EBAY_FR": "Non applicable",
    "EBAY_GB": "Does not apply",
    "EBAY_DE": "Nicht zutreffend",
    "EBAY_US": "Does not apply",
}
PRODUCT_IDENTIFIER_OPERATOR_HINT = {
    "EBAY_FR": (
        "Texte libre. Saisissez la référence fabricant, ou « Non applicable » "
        "si le produit n'en a pas."
    ),
    "EBAY_DE": (
        "Texte libre. Saisissez la référence fabricant, ou « Nicht zutreffend » "
        "si le produit n'en a pas."
    ),
    "EBAY_GB": (
        "Free text. Enter the manufacturer part number, or « Does not apply » "
        "if the product has none."
    ),
    "EBAY_US": (
        "Free text. Enter the manufacturer part number, or « Does not apply » "
        "if the product has none."
    ),
}
IDENTIFIER_FALLBACK_COMMENT = (
    "eBay Brand/MPN pair: marketplace identifier-unavailable text because the "
    "source has no manufacturer part number."
)


def ascii_fold(value: str) -> str:
    folded = unicodedata.normalize("NFKD", value.casefold())
    return "".join(character for character in folded if not unicodedata.combining(character))


def normalize_aspect_name(name: str) -> str:
    return _SKU_COMPONENT.sub(" ", ascii_fold(name)).strip()


def is_automatic_aspect_evidence(aspect, definition, request) -> bool:
    """Allow only explicit, traceable automatic eBay fallbacks."""
    unavailable = PRODUCT_IDENTIFIER_UNAVAILABLE.get(request.marketplace_id, "Does not apply")
    if (
        definition.required
        and definition.mode == "FREE_TEXT"
        and aspect.value == unavailable
        and aspect.evidence == "AUTO_NOT_APPLICABLE"
    ):
        return True
    return (
        definition.required
        and definition.mode == "SELECTION_ONLY"
        and aspect.value in definition.allowed_values
        and aspect.evidence == "AUTO_CLOSEST_EBAY_VALUE"
    )


def is_mpn_aspect_name(name: str) -> bool:
    return normalize_aspect_name(name) in MPN_ASPECT_NAMES


def mpn_operator_hint(marketplace_id: str) -> str | None:
    return PRODUCT_IDENTIFIER_OPERATOR_HINT.get(marketplace_id)


def aspect_value(draft: PreparedListingDraft, names: set[str]) -> str | None:
    for aspect in draft.proposal.aspects:
        if normalize_aspect_name(aspect.name) in names and aspect.value:
            return aspect.value
    return None


def aspect_name(draft: PreparedListingDraft, names: set[str]) -> str | None:
    for aspect in draft.proposal.aspects:
        if normalize_aspect_name(aspect.name) in names:
            return aspect.name
    return None


def _definition_by_aliases(definitions, names: set[str]):
    for definition in definitions:
        if normalize_aspect_name(definition.name) in names:
            return definition
    return None


def ensure_brand_mpn_requirement(
    draft: PreparedListingDraft,
    request: ListingPreparationRequest,
) -> tuple[PreparedListingDraft, ListingPreparationRequest]:
    """Require Brand/MPN for publication even when Taxonomy omits the MPN specific.

    eBay validates the pair as product identifiers on getListingFees. Brand follows
    the category aspect (list or free text). MPN is free text; the operator types
    the real reference or the official marketplace unavailable wording.
    """

    aspects = list(request.aspects)
    proposal_aspects = list(draft.proposal.aspects)
    mpn_def = _definition_by_aliases(aspects, MPN_ASPECT_NAMES)
    if mpn_def is None:
        mpn_def = AspectDefinition(
            MPN_ASPECT_LABELS.get(draft.marketplace_id, "Manufacturer Part Number"),
            True,
            "FREE_TEXT",
            "SINGLE",
            (),
        )
        aspects.append(mpn_def)
    elif not mpn_def.required:
        mpn_def = replace(mpn_def, required=True)
        aspects = [
            mpn_def if normalize_aspect_name(item.name) in MPN_ASPECT_NAMES else item
            for item in aspects
        ]
    if not any(is_mpn_aspect_name(aspect.name) for aspect in proposal_aspects):
        proposal_aspects.append(AspectProposal(mpn_def.name, None, None))
    brand_def = _definition_by_aliases(aspects, BRAND_ASPECT_NAMES)
    if brand_def is None:
        brand_def = AspectDefinition(
            BRAND_ASPECT_LABELS.get(draft.marketplace_id, "Brand"),
            True,
            "FREE_TEXT",
            "SINGLE",
            (),
        )
        aspects.append(brand_def)
    elif not brand_def.required:
        brand_def = replace(brand_def, required=True)
        aspects = [
            brand_def if normalize_aspect_name(item.name) in BRAND_ASPECT_NAMES else item
            for item in aspects
        ]
    if not any(normalize_aspect_name(aspect.name) in BRAND_ASPECT_NAMES for aspect in proposal_aspects):
        proposal_aspects.append(AspectProposal(brand_def.name, None, None))
    new_request = request if tuple(aspects) == request.aspects else replace(request, aspects=tuple(aspects))
    new_draft = (
        draft
        if tuple(proposal_aspects) == draft.proposal.aspects
        else replace(draft, proposal=replace(draft.proposal, aspects=tuple(proposal_aspects)))
    )
    return new_draft, new_request


def apply_unavailable_product_identifier(
    draft: PreparedListingDraft,
) -> tuple[PreparedListingDraft, str | None]:
    """Fill a missing required MPN with eBay's localized unavailable identifier.

    ChatGPT may leave Manufacturer Part Number null when the source has none.
    eBay still requires the Brand/MPN pair at publication. This does not invent
    a manufacturer reference; it records the official marketplace text.
    """

    brand = aspect_value(draft, BRAND_ASPECT_NAMES)
    mpn = aspect_value(draft, MPN_ASPECT_NAMES)
    mpn_aspect = aspect_name(draft, MPN_ASPECT_NAMES)
    fallback = PRODUCT_IDENTIFIER_UNAVAILABLE.get(draft.marketplace_id)
    if not brand or mpn or not mpn_aspect or not fallback:
        return draft, None
    aspects = tuple(
        replace(aspect, value=fallback, evidence=fallback)
        if aspect.name == mpn_aspect and not aspect.value
        else aspect
        for aspect in draft.proposal.aspects
    )
    filled = replace(draft, proposal=replace(draft.proposal, aspects=aspects))
    return filled, mpn_aspect
