from projects.seller_workspace.services.ebay.listing.aspect_completion import (
    MissingRequiredAspectsError,
    apply_operator_aspect_values,
    attested_aspect_names,
    complete_listing_images,
    fill_required_aspects_from_source,
    missing_required_aspects,
    normalize_taxonomy_number_aspects,
    repair_listing_proposal,
    review_required_aspect_fields,
)
from projects.seller_workspace.services.ebay.listing.models import (
    AspectDefinition,
    AspectProposal,
    CanonicalProduct,
    CategoryCandidate,
    CategoryResolution,
    ListingContractError,
    ListingPreparationRequest,
    ListingProposal,
    PreparedListingDraft,
)
from projects.seller_workspace.services.ebay.listing.product_identifiers import ensure_brand_mpn_requirement
from projects.seller_workspace.services.ebay.listing.validator import (
    ListingValidationError,
    validate_human_corrected_listing_proposal,
    validate_listing_proposal,
)


def _request(facts, aspects):
    return ListingPreparationRequest(
        "EBAY_DE",
        CanonicalProduct(
            "amazon",
            "B0F95TFMSY",
            "https://www.amazon.de/dp/B0F95TFMSY",
            "Damen Tanktop",
            "Baumwolle",
            facts,
            ("https://m.media-amazon.com/images/I/main.jpg",),
        ),
        CategoryCandidate("9", "Tops", ("Kleidung", "Tops"), True),
        aspects,
    )


def _proposal(*aspects):
    return ListingProposal(
        "Damen Tanktop",
        "Baumwolle",
        aspects,
        ("https://m.media-amazon.com/images/I/main.jpg",),
        "https://m.media-amazon.com/images/I/main.jpg",
    )


def _draft(proposal):
    return PreparedListingDraft(
        "EBAY_DE",
        "B0F95TFMSY",
        CategoryResolution("9", "tops", "Tanktop"),
        proposal,
    )


def test_taxonomy_number_aspect_discards_supplier_prose_and_normalizes_decimal():
    proposal = _proposal(
        AspectProposal("Garantie de durabilité", "8 à 10 ans", "durée de vie de 8 à 10 ans"),
        AspectProposal("Valeur numérique", "12,5", "12,5"),
    )
    definitions = (
        AspectDefinition(
            "Garantie de durabilité", False, "FREE_TEXT", "SINGLE", (), data_type="NUMBER"
        ),
        AspectDefinition(
            "Valeur numérique", False, "FREE_TEXT", "SINGLE", (), data_type="NUMBER"
        ),
    )

    normalized = normalize_taxonomy_number_aspects(proposal, definitions)

    assert normalized.aspects[0].value is None
    assert normalized.aspects[0].evidence is None
    assert normalized.aspects[1].value == "12.5"
    assert normalized.aspects[1].evidence == "12,5"


CLOTHING_ASPECTS = (
    AspectDefinition("Marke", True, "FREE_TEXT", "SINGLE", ()),
    AspectDefinition("Farbe", True, "SELECTION_ONLY", "SINGLE", ("Rot", "Blau", "Schwarz")),
    AspectDefinition("Größe", True, "SELECTION_ONLY", "SINGLE", ("S", "M", "L", "XL")),
)


def test_source_facts_fill_matching_required_size_but_not_unlisted_color():
    proposal = _proposal(
        AspectProposal("Marke", "Amazon Essentials", "Amazon Essentials"),
        AspectProposal("Farbe", None, None),
        AspectProposal("Größe", None, None),
    )
    request = _request({"Größe": "L", "Farbe": "Ziegelrot"}, CLOTHING_ASPECTS)

    filled, names = fill_required_aspects_from_source(proposal, request)

    assert names == ("Größe",)
    assert filled.aspects[2].value == "L"
    assert filled.aspects[2].evidence == "L"
    assert filled.aspects[1].value is None
    missing = missing_required_aspects(filled, request)
    assert [item["name"] for item in missing] == ["Farbe"]
    assert missing[0]["sourceHint"] == "Ziegelrot"
    assert missing[0]["allowedValues"] == ["Rot", "Blau", "Schwarz"]


def test_operator_must_pick_an_allowed_ebay_color():
    draft = _draft(
        _proposal(
            AspectProposal("Marke", "Amazon Essentials", "Amazon Essentials"),
            AspectProposal("Farbe", None, None),
            AspectProposal("Größe", "L", "L"),
        )
    )
    request = _request({"Größe": "L"}, CLOTHING_ASPECTS)

    filled, names = apply_operator_aspect_values(
        draft,
        request,
        [{"name": "Farbe", "value": "rot"}],
    )

    assert names == {"Farbe"}
    assert filled.proposal.aspects[1].value == "Rot"

    try:
        apply_operator_aspect_values(
            draft,
            request,
            [{"name": "Farbe", "value": "Ziegelrot"}],
        )
    except ListingContractError as exc:
        assert "allowed eBay value" in str(exc)
    else:
        raise AssertionError("expected ListingContractError")


def test_missing_required_aspects_error_lists_operator_fields():
    error = MissingRequiredAspectsError(
        [{"name": "Farbe"}, {"name": "Ärmellänge"}],
        [{"name": "Marke", "currentValue": "VEVOR"}, {"name": "Farbe"}, {"name": "Ärmellänge"}],
    )
    assert "Farbe" in str(error)
    assert error.missing_aspects[1]["name"] == "Ärmellänge"
    extra = error.to_api_extra()
    assert extra["code"] == "required_aspect_missing"
    assert extra["missingAspects"][0]["name"] == "Farbe"
    assert extra["requiredAspects"][0]["currentValue"] == "VEVOR"


def test_repair_maps_brand_alias_to_taxonomy_name_and_drops_unknown_aspects():
    request = _request(
        {"Tempur": "Tempur"},
        (
            AspectDefinition("Brand", True, "FREE_TEXT", "SINGLE", ()),
            AspectDefinition("Härtegrad", True, "SELECTION_ONLY", "SINGLE", ("Weich", "Mittel", "Hart")),
        ),
    )
    proposal = _proposal(
        AspectProposal("Marke", "Tempur", "Tempur"),
        AspectProposal("Härtegrad", None, None),
        AspectProposal("InventedSpec", "Foam", "Foam"),
    )

    repaired = repair_listing_proposal(proposal, request)

    assert [aspect.name for aspect in repaired.aspects] == ["Brand", "Härtegrad"]
    assert repaired.aspects[0].value == "Tempur"
    assert repaired.aspects[1].value is None


def test_repair_drops_brand_alias_when_category_has_no_brand_aspect():
    request = _request(
        {"Härtegrad": "Weich"},
        (
            AspectDefinition("Härtegrad", True, "SELECTION_ONLY", "SINGLE", ("Weich", "Mittel", "Hart")),
        ),
    )
    proposal = _proposal(
        AspectProposal("Marke", "Tempur", "Tempur"),
        AspectProposal("Härtegrad", None, None),
    )

    repaired = repair_listing_proposal(proposal, request)

    assert [aspect.name for aspect in repaired.aspects] == ["Härtegrad"]
    assert repaired.aspects[0].value is None


def test_repair_keeps_hyphen_space_evidence_and_drops_invented_excerpts():
    request = _request(
        {},
        (
            AspectDefinition("Marke", True, "FREE_TEXT", "SINGLE", ()),
            AspectDefinition("Konnektivität", False, "FREE_TEXT", "SINGLE", ()),
            AspectDefinition("Kabellose Technologie", False, "FREE_TEXT", "SINGLE", ()),
        ),
    )
    request = ListingPreparationRequest(
        request.marketplace_id,
        CanonicalProduct(
            request.source.source_type,
            request.source.source_id,
            request.source.source_url,
            "Turtle Beach Stealth 600",
            "Umschalten zwischen kabellosen und Bluetooth-Verbindungen.",
            {},
            request.source.images,
        ),
        request.category,
        request.aspects,
    )
    proposal = _proposal(
        AspectProposal("Marke", "Turtle Beach", "Turtle Beach"),
        AspectProposal(
            "Konnektivität",
            "Kabellos; Bluetooth",
            "zwischen kabellosen und Bluetooth Verbindungen",
        ),
        AspectProposal("Kabellose Technologie", "NFC", "invented radio protocol"),
    )

    repaired = repair_listing_proposal(proposal, request)

    assert repaired.aspects[1].value == "Kabellos; Bluetooth"
    assert repaired.aspects[1].evidence == "zwischen kabellosen und Bluetooth Verbindungen"
    assert repaired.aspects[2].value is None
    assert repaired.aspects[2].evidence is None


def test_repair_rewrites_evidence_to_the_value_when_only_the_value_is_in_source():
    request = _request({"brand": "Amazon Essentials"}, CLOTHING_ASPECTS[:1])
    proposal = _proposal(AspectProposal("Marke", "Amazon Essentials", "Visit the storefront"))

    repaired = repair_listing_proposal(proposal, request)

    assert repaired.aspects[0].value == "Amazon Essentials"
    assert repaired.aspects[0].evidence == "Amazon Essentials"


def test_missing_mpn_is_free_text_for_the_operator_even_without_taxonomy_aspect():
    draft = _draft(
        _proposal(
            AspectProposal("Marke", "Amazon Essentials", "Amazon Essentials"),
            AspectProposal("Farbe", "Schwarz", "Schwarz"),
            AspectProposal("Größe", "L", "L"),
        )
    )
    request = _request({}, CLOTHING_ASPECTS)

    filled, request = ensure_brand_mpn_requirement(draft, request)
    missing = missing_required_aspects(filled.proposal, request)

    assert [item["name"] for item in missing] == ["Herstellernummer"]
    assert missing[0]["mode"] == "FREE_TEXT"
    assert missing[0]["allowedValues"] == []
    assert "Nicht zutreffend" in missing[0]["operatorHint"]

    completed, names = apply_operator_aspect_values(
        filled,
        request,
        [{"name": "Herstellernummer", "value": "Nicht zutreffend"}],
    )
    assert names == {"Herstellernummer"}
    assert completed.proposal.aspects[-1].value == "Nicht zutreffend"


def test_operator_can_save_a_subset_of_missing_required_aspects():
    draft = _draft(
        _proposal(
            AspectProposal("Marke", "Amazon Essentials", "Amazon Essentials"),
            AspectProposal("Farbe", None, None),
            AspectProposal("Größe", None, None),
        )
    )
    request = _request({}, CLOTHING_ASPECTS)

    filled, names = apply_operator_aspect_values(
        draft,
        request,
        [{"name": "Farbe", "value": "Schwarz"}],
        require_complete=False,
    )

    assert names == {"Farbe"}
    assert filled.proposal.aspects[1].value == "Schwarz"
    assert filled.proposal.aspects[2].value is None


def test_title_dimension_triplet_fills_required_length_width_height():
    proposal = _proposal(
        AspectProposal("Marke", "VEVOR", "VEVOR"),
        AspectProposal("Länge", None, None),
        AspectProposal("Breite", None, None),
        AspectProposal("Höhe", None, None),
        AspectProposal("Härtegrad", None, None),
    )
    request = ListingPreparationRequest(
        "EBAY_DE",
        CanonicalProduct(
            "vevor",
            "010632599340",
            "https://www.vevor.de/matratze-p_010632599340",
            "VEVOR japanische Futon-Matratze (2032 x 1372 x 89 mm)",
            "",
            {"brand": "VEVOR"},
            ("https://img.example/futon.jpg",),
        ),
        CategoryCandidate("9", "Matratzen", ("Haus", "Matratzen"), True),
        (
            AspectDefinition("Marke", True, "FREE_TEXT", "SINGLE", ()),
            AspectDefinition("Länge", True, "FREE_TEXT", "SINGLE", ()),
            AspectDefinition("Breite", True, "FREE_TEXT", "SINGLE", ()),
            AspectDefinition("Höhe", True, "FREE_TEXT", "SINGLE", ()),
            AspectDefinition("Härtegrad", True, "SELECTION_ONLY", "SINGLE", ("Weich", "Mittel", "Hart")),
        ),
    )

    filled, names = fill_required_aspects_from_source(proposal, request)

    assert set(names) == {"Länge", "Breite", "Höhe"}
    by_name = {aspect.name: aspect.value for aspect in filled.aspects}
    assert by_name["Länge"] == "2032 mm"
    assert by_name["Breite"] == "1372 mm"
    assert by_name["Höhe"] == "89 mm"
    assert [item["name"] for item in missing_required_aspects(filled, request)] == ["Härtegrad"]


def test_repair_keeps_split_millimetre_evidence_from_a_title_triplet():
    proposal = _proposal(
        AspectProposal("Breite", "1372 mm", "1372 mm"),
        AspectProposal("Länge", "2032 mm", "2032 mm"),
    )
    request = ListingPreparationRequest(
        "EBAY_DE",
        CanonicalProduct(
            "vevor",
            "010632599340",
            "https://www.vevor.de/matratze-p_010632599340",
            "VEVOR japanische Futon-Matratze (2032 x 1372 x 89 mm)",
            "",
            {"brand": "VEVOR"},
            ("https://img.example/futon.jpg",),
        ),
        CategoryCandidate("9", "Matratzen", ("Haus", "Matratzen"), True),
        (
            AspectDefinition("Breite", True, "FREE_TEXT", "SINGLE", ()),
            AspectDefinition("Länge", True, "FREE_TEXT", "SINGLE", ()),
        ),
    )

    repaired = repair_listing_proposal(proposal, request)

    assert repaired.aspects[0].value == "1372 mm"
    assert repaired.aspects[1].value == "2032 mm"


def test_repair_keeps_required_operator_selection_without_source_evidence():
    proposal = _proposal(
        AspectProposal("Marke", "VEVOR", "VEVOR"),
        AspectProposal("Härtegrad", "Weich", "Weich"),
        AspectProposal("Farbe", "Anthrazit", "Anthrazit"),
    )
    request = ListingPreparationRequest(
        "EBAY_DE",
        CanonicalProduct(
            "vevor",
            "010632599340",
            "https://www.vevor.de/matratze-p_010632599340",
            "VEVOR japanische Futon-Matratze (2032 x 1372 x 89 mm)",
            "",
            {"brand": "VEVOR"},
            ("https://img.example/futon.jpg",),
        ),
        CategoryCandidate("9", "Matratzen", ("Haus", "Matratzen"), True),
        (
            AspectDefinition("Marke", True, "FREE_TEXT", "SINGLE", ()),
            AspectDefinition("Härtegrad", True, "SELECTION_ONLY", "SINGLE", ("Weich", "Mittel", "Hart")),
            AspectDefinition("Farbe", False, "FREE_TEXT", "SINGLE", ()),
        ),
    )

    dropped = repair_listing_proposal(proposal, request)
    kept = repair_listing_proposal(proposal, request, keep_required=True)

    assert dropped.aspects[1].value is None
    assert kept.aspects[1].value == "Weich"
    assert kept.aspects[2].value is None
    assert missing_required_aspects(kept, request) == []
    fields = review_required_aspect_fields(kept, request)
    assert [item["name"] for item in fields] == ["Marke", "Härtegrad"]
    assert fields[0]["currentValue"] == "VEVOR"
    assert fields[1]["currentValue"] == "Weich"
    assert fields[1]["allowedValues"] == ["Weich", "Mittel", "Hart"]
    assert attested_aspect_names(kept, request) == {"Härtegrad"}


def test_fill_overwrites_required_dimension_that_lacks_source_evidence():
    proposal = _proposal(
        AspectProposal("Marke", "VEVOR", "VEVOR"),
        AspectProposal("Länge", "99 cm", "invented excerpt"),
        AspectProposal("Härtegrad", None, None),
    )
    request = ListingPreparationRequest(
        "EBAY_DE",
        CanonicalProduct(
            "vevor",
            "010632599340",
            "https://www.vevor.de/matratze-p_010632599340",
            "VEVOR Futon-Matratze japanische Tatami 2032 x 991 x 89 mm",
            "",
            {"brand": "VEVOR"},
            ("https://img.example/futon.jpg",),
        ),
        CategoryCandidate("9", "Matratzen", ("Haus", "Matratzen"), True),
        (
            AspectDefinition("Marke", True, "FREE_TEXT", "SINGLE", ()),
            AspectDefinition("Länge", True, "FREE_TEXT", "SINGLE", ()),
            AspectDefinition("Härtegrad", True, "SELECTION_ONLY", "SINGLE", ("Weich", "Mittel", "Hart")),
        ),
    )

    filled, names = fill_required_aspects_from_source(proposal, request)
    repaired = repair_listing_proposal(filled, request)
    filled, names = fill_required_aspects_from_source(repaired, request)

    assert "Länge" in names
    by_name = {aspect.name: aspect for aspect in filled.aspects}
    assert by_name["Länge"].value == "2032 mm"
    assert by_name["Länge"].evidence == "2032 mm"
    names = [item["name"] for item in review_required_aspect_fields(filled, request)]
    assert names == ["Marke", "Länge", "Härtegrad"]
    haerte = next(item for item in review_required_aspect_fields(filled, request) if item["name"] == "Härtegrad")
    assert haerte["currentValue"] is None


def test_operator_can_update_an_already_filled_required_aspect():
    draft = _draft(
        _proposal(
            AspectProposal("Marke", "VEVOR", "VEVOR"),
            AspectProposal("Härtegrad", "Mittel", "Mittel"),
        )
    )
    request = ListingPreparationRequest(
        "EBAY_DE",
        CanonicalProduct(
            "vevor",
            "010632599340",
            "https://www.vevor.de/matratze-p_010632599340",
            "VEVOR Futon-Matratze japanische Tatami 2032 x 991 x 89 mm",
            "",
            {"brand": "VEVOR"},
            ("https://img.example/futon.jpg",),
        ),
        CategoryCandidate("9", "Matratzen", ("Haus", "Matratzen"), True),
        (
            AspectDefinition("Marke", True, "FREE_TEXT", "SINGLE", ()),
            AspectDefinition("Härtegrad", True, "SELECTION_ONLY", "SINGLE", ("Weich", "Mittel", "Hart")),
        ),
    )

    filled, names = apply_operator_aspect_values(
        draft,
        request,
        [{"name": "Härtegrad", "value": "Weich"}],
        require_complete=False,
    )

    assert names == {"Härtegrad"}
    assert filled.proposal.aspects[1].value == "Weich"


def test_review_accepts_operator_haertegrad_without_supplier_evidence():
    images = ("https://img.example/futon.jpg",)
    request = ListingPreparationRequest(
        "EBAY_DE",
        CanonicalProduct(
            "vevor",
            "010632599340",
            "https://www.vevor.de/matratze-p_010632599340",
            "VEVOR Futon-Matratze japanische Tatami 2032 x 991 x 89 mm",
            "",
            {"brand": "VEVOR"},
            images,
        ),
        CategoryCandidate("9", "Matratzen", ("Haus", "Matratzen"), True),
        (
            AspectDefinition("Marke", True, "FREE_TEXT", "SINGLE", ()),
            AspectDefinition("Härtegrad", True, "SELECTION_ONLY", "SINGLE", ("Weich", "Mittel", "Hart")),
        ),
    )
    proposal = ListingProposal(
        request.source.title,
        "A captured futon.",
        (
            AspectProposal("Marke", "VEVOR", "VEVOR"),
            AspectProposal("Härtegrad", "Weich", "Weich"),
        ),
        images,
        images[0],
    )

    validate_human_corrected_listing_proposal(
        request,
        proposal,
        corrected_aspect_names={"Härtegrad"},
    )
    try:
        validate_listing_proposal(request, proposal)
    except ListingValidationError as exc:
        assert any(issue.code == "aspect_evidence_not_found" for issue in exc.issues)
    else:
        raise AssertionError("expected ListingValidationError")


def test_operator_form_keeps_brand_and_manufacturer_as_separate_ebay_aspects():
    request = ListingPreparationRequest(
        "EBAY_DE",
        CanonicalProduct(
            "vevor",
            "010632599340",
            "https://www.vevor.de/matratze-p_010632599340",
            "VEVOR Futon-Matratze japanische Tatami 2032 x 991 x 89 mm",
            "",
            {"brand": "VEVOR"},
            ("https://img.example/futon.jpg",),
        ),
        CategoryCandidate("9", "Matratzen", ("Haus", "Matratzen"), True),
        (
            AspectDefinition("Marke", True, "FREE_TEXT", "SINGLE", ()),
            AspectDefinition("Hersteller", True, "FREE_TEXT", "SINGLE", ()),
            AspectDefinition("Härtegrad", True, "SELECTION_ONLY", "SINGLE", ("Weich", "Mittel", "Hart")),
        ),
    )
    draft = _draft(
        _proposal(
            AspectProposal("Marke", "VEVOR", "VEVOR"),
            AspectProposal("Hersteller", None, None),
            AspectProposal("Härtegrad", None, None),
        )
    )

    fields = review_required_aspect_fields(draft.proposal, request)
    assert [item["name"] for item in fields] == ["Marke", "Hersteller", "Härtegrad"]
    assert fields[0]["currentValue"] == "VEVOR"

    filled, names = apply_operator_aspect_values(
        draft,
        request,
        [
            {"name": "Hersteller", "value": "VEVOR"},
            {"name": "Hersteller", "value": "VEVOR"},
            {"name": "Härtegrad", "value": "Weich"},
        ],
        require_complete=False,
    )

    by_name = {aspect.name: aspect.value for aspect in filled.proposal.aspects}
    assert names == {"Hersteller", "Härtegrad"}
    assert by_name["Marke"] == "VEVOR"
    assert by_name["Hersteller"] == "VEVOR"
    assert by_name["Härtegrad"] == "Weich"


def test_review_repair_does_not_replace_brand_with_manufacturer():
    request = _request(
        {"brand": "VEVOR"},
        (
            AspectDefinition("Hersteller", False, "FREE_TEXT", "SINGLE", ()),
            AspectDefinition("Härtegrad", True, "SELECTION_ONLY", "SINGLE", ("Weich", "Mittel")),
        ),
    )
    draft = _draft(
        _proposal(
            AspectProposal("Marke", "VEVOR", "VEVOR"),
            AspectProposal("Hersteller", None, None),
            AspectProposal("Härtegrad", "Weich", "AUTO_CLOSEST_EBAY_VALUE"),
        )
    )

    ensured_draft, ensured_request = ensure_brand_mpn_requirement(draft, request)
    repaired = repair_listing_proposal(ensured_draft.proposal, ensured_request)
    by_name = {aspect.name: aspect.value for aspect in repaired.aspects}

    assert by_name["Marke"] == "VEVOR"
    assert by_name["Hersteller"] is None


def test_fill_does_not_replace_operator_mpn_with_a_supplier_sku():
    proposal = _proposal(
        AspectProposal("Marke", "VEVOR", "VEVOR"),
        AspectProposal("Herstellernummer", "KZ-003", "KZ-003"),
        AspectProposal("Härtegrad", "Weich", "Weich"),
    )
    request = ListingPreparationRequest(
        "EBAY_DE",
        CanonicalProduct(
            "vevor",
            "010632599340",
            "https://www.vevor.de/matratze-p_010632599340",
            "VEVOR Futon-Matratze japanische Tatami 2032 x 991 x 89 mm",
            "",
            {"brand": "VEVOR", "sku": "BYTTM39INCH326VAO001V0"},
            ("https://img.example/futon.jpg",),
        ),
        CategoryCandidate("9", "Matratzen", ("Haus", "Matratzen"), True),
        (
            AspectDefinition("Marke", True, "FREE_TEXT", "SINGLE", ()),
            AspectDefinition("Herstellernummer", True, "FREE_TEXT", "SINGLE", ()),
            AspectDefinition("Härtegrad", True, "SELECTION_ONLY", "SINGLE", ("Weich", "Mittel", "Hart")),
        ),
    )

    filled, names = fill_required_aspects_from_source(proposal, request)
    kept = repair_listing_proposal(filled, request, keep_required=True)

    assert names == ()
    by_name = {aspect.name: aspect.value for aspect in kept.aspects}
    assert by_name["Herstellernummer"] == "KZ-003"
    assert by_name["Härtegrad"] == "Weich"


def test_complete_listing_images_keeps_chatgpt_order_then_appends_omitted_source_photos():
    images = (
        "https://img.example/1.jpg",
        "https://img.example/2.jpg",
        "https://img.example/3.jpg",
        "https://img.example/4.jpg",
    )
    request = ListingPreparationRequest(
        "EBAY_FR",
        CanonicalProduct(
            "amazon",
            "B0F95TFMSY",
            "https://www.amazon.fr/dp/B0F95TFMSY",
            "Tapis",
            "",
            {},
            images,
        ),
        CategoryCandidate("9", "Tapis", ("Maison", "Tapis"), True),
        CLOTHING_ASPECTS,
    )
    proposal = ListingProposal(
        "Tapis",
        "Coton",
        (),
        (images[2], images[0]),
        images[2],
    )

    completed = complete_listing_images(proposal, request)

    assert completed.images == (images[2], images[0], images[1], images[3])
    assert completed.primary_image == images[2]


def test_complete_listing_images_falls_back_to_source_order_when_model_dropped_all():
    images = (
        "https://img.example/1.jpg",
        "https://img.example/2.jpg",
    )
    request = ListingPreparationRequest(
        "EBAY_FR",
        CanonicalProduct(
            "amazon",
            "B0F95TFMSY",
            "https://www.amazon.fr/dp/B0F95TFMSY",
            "Tapis",
            "",
            {},
            images,
        ),
        CategoryCandidate("9", "Tapis", ("Maison", "Tapis"), True),
        CLOTHING_ASPECTS,
    )
    proposal = ListingProposal(
        "Tapis",
        "Coton",
        (),
        ("https://invented.invalid/photo.jpg",),
        "https://invented.invalid/photo.jpg",
    )

    completed = complete_listing_images(proposal, request)

    assert completed.images == images
    assert completed.primary_image == images[0]
