import json

from projects.seller_workspace.services.ebay.listing.models import (
    AspectDefinition,
    CanonicalProduct,
    CategoryCandidate,
    CategoryResolutionRequest,
    ListingPreparationRequest,
)
from projects.seller_workspace.services.ebay.llm.prompt_contracts import (
    category_prompt_contract,
    listing_fields_prompt_contract,
    render_chat_prompt,
)


def _source():
    return CanonicalProduct(
        "amazon",
        "B0FXG8GV2B",
        "https://www.amazon.co.uk/dp/B0FXG8GV2B",
        "ACME fan",
        "Quiet USB fan",
        {"Brand": "ACME", "Colour": "Black"},
        ("https://m.media-amazon.com/images/I/main.jpg",),
    )


def test_category_chat_prompt_contains_cleaned_source_candidates_and_schema():
    request = CategoryResolutionRequest(
        "EBAY_GB",
        _source(),
        (CategoryCandidate("123", "Fans", ("Home", "Fans"), True),),
    )

    contract = category_prompt_contract(request)
    prompt = render_chat_prompt(contract)

    assert contract.input_payload == request.to_dict()
    assert "CLEANED SOURCE AND EBAY CONTEXT (JSON)" in prompt
    assert '"selected_category_id"' in prompt
    assert '"refined_query"' in prompt
    assert "AVAILABLE EBAY CATEGORY IDS" in prompt
    assert 'Never return selected_category_id as null' in prompt
    assert "every candidate is semantically wrong" in prompt
    assert '"category_id": "123"' in prompt
    assert "Return only the JSON object" in prompt
    assert "short, contiguous, verbatim excerpt" in prompt
    assert "strict RFC 8259 JSON" in prompt
    assert "exactly one RFC 8259 JSON object on one line" in prompt
    assert "JSON SELF-CHECK" in prompt
    assert "parse your own output with a standard JSON parser" in prompt
    assert "VEVOR 5\\\" IPS" in prompt
    assert "MAIN PRODUCT IMAGE" not in prompt
    request = ListingPreparationRequest(
        "EBAY_GB",
        _source(),
        CategoryCandidate("123", "Fans", ("Home", "Fans"), True),
        (
            AspectDefinition("Brand", True, "FREE_TEXT", "SINGLE", (), 65),
            AspectDefinition("Colour", False, "SELECTION_ONLY", "SINGLE", ("Black", "White")),
        ),
    )

    contract = listing_fields_prompt_contract(request)
    prompt = render_chat_prompt(contract)
    context = contract.input_payload

    assert context["required_aspect_names"] == ["Brand"]
    assert [aspect["name"] for aspect in context["aspects"]] == ["Brand", "Colour"]
    assert context["aspects"][0]["required"] is True
    assert context["aspects"][0]["max_length"] == 65
    assert context["aspects"][1]["max_length"] == 65
    assert context["aspects"][1]["allowed_values"] == ["Black", "White"]
    assert context["description_policy"]["html_or_markdown_allowed"] is False
    assert context["description_policy"]["template"] == "none"
    assert "{{IMAGE:1}}" not in prompt
    assert "REQUIRED EBAY ASPECT NAMES" in prompt
    assert json.dumps(["Brand"], indent=2) in prompt
    assert "Evidence must use consecutive source words" in prompt
    assert "strict RFC 8259 JSON" in prompt
    assert "semantic meaning of the eBay aspect" in prompt
    assert "selected product variant explicitly states a pack count" in prompt
    assert "package count is not a capacity" in prompt
    assert "CLEANED SOURCE JSON" in prompt
    assert "matching source fact exists" in prompt
    assert "supplier product description" in prompt
    assert "contiguous size triplet" in prompt
    assert "1372 mm" in prompt
    assert "inferred" in prompt
    assert "Länge/Breite/Höhe" in prompt
    assert "Never invent a hardness, colour or size" in prompt
    assert "selected child ASIN" in prompt
    assert "retailer variant/style label" in prompt
    assert "normally 1 to 20 consecutive words" in prompt
    assert "copy characters from the fact value only" in prompt
    assert '\"evidence\":\"2\"' in prompt
    assert "One evidence excerpt must justify the complete aspect value" in prompt
    assert "must not contain an unescaped JSON structural quote" in prompt
    assert "JSON SELF-CHECK" in prompt
    assert "parse your own output with a standard JSON parser" in prompt
    assert "VEVOR 5\\\" IPS" in prompt
    assert "5\\\"" in prompt
    assert "at most max_length Unicode characters" in prompt
    assert "count every non-null aspect value against max_length" in prompt
    assert "MANDATORY RESPONSE TEMPLATE" in prompt
    assert '"name": "Brand",\n      "value": null,\n      "evidence": null' in prompt
    assert '"name": "Colour",\n      "value": null,\n      "evidence": null' in prompt
    assert '"primary_image": "https://m.media-amazon.com/images/I/main.jpg"' in prompt
    assert "MAIN PRODUCT IMAGE" in prompt
    assert "URL: https://m.media-amazon.com/images/I/main.jpg" in prompt
    assert "![](https://m.media-amazon.com/images/I/main.jpg)" in prompt
    assert "add factual details you can actually read from it" in prompt
    assert "additional factual details visibly present on the MAIN PRODUCT IMAGE" in prompt
    assert "images must contain every candidate_images URL" in prompt
    assert "Do not drop a source photo" in prompt
    assert "commercially strong eBay title" in prompt
    assert "Front-load" in prompt
    assert "buyer keywords most likely to be searched" in prompt
    assert "Aim for 70 to 80 characters" in prompt
    assert "never pad the title" in prompt
    assert "Avoid generic titles and filler words" in prompt
    assert "absolute maximum is 80" in prompt


def test_fields_prompt_compacts_large_enumerations_to_source_matches():
    source = CanonicalProduct(
        "amazon",
        "ASIN",
        None,
        "Product made in France",
        "",
        {},
        ("https://example.test/image.jpg",),
    )
    countries = tuple(["France", "Chine"] + [f"Country {index}" for index in range(60)])
    request = ListingPreparationRequest(
        "EBAY_FR",
        source,
        CategoryCandidate("123", "Example", ("Example",), True),
        (AspectDefinition("Pays d'origine", False, "SELECTION_ONLY", "SINGLE", countries),),
    )

    aspect = listing_fields_prompt_contract(request).input_payload["aspects"][0]

    assert aspect["allowed_values"] == ["France"]
    assert aspect["allowed_values_total"] == 62
    assert aspect["allowed_values_omitted_from_prompt"] == 61
    assert "server-side" in aspect["large_enumeration_policy"]
    assert request.aspects[0].allowed_values == countries


def test_fields_prompt_does_not_confuse_country_substrings_with_evidence():
    source = CanonicalProduct(
        "amazon",
        "ASIN",
        None,
        "Running machine",
        "",
        {},
        ("https://example.test/image.jpg",),
    )
    countries = tuple(["Chine"] + [f"Country {index}" for index in range(51)])
    request = ListingPreparationRequest(
        "EBAY_FR",
        source,
        CategoryCandidate("123", "Example", ("Example",), True),
        (AspectDefinition("Pays d'origine", False, "SELECTION_ONLY", "SINGLE", countries),),
    )

    aspect = listing_fields_prompt_contract(request).input_payload["aspects"][0]

    assert aspect["allowed_values"] == []


def test_fields_prompt_adds_sales_copy_and_image_slots_for_visual_templates():
    request = ListingPreparationRequest(
        "EBAY_DE",
        _source(),
        CategoryCandidate("123", "Fans", ("Home", "Fans"), True),
        (AspectDefinition("Brand", True, "FREE_TEXT", "SINGLE", (), 65),),
        description_template="story_v1",
    )

    prompt = render_chat_prompt(listing_fields_prompt_contract(request))
    policy = listing_fields_prompt_contract(request).input_payload["description_policy"]

    assert policy["llm_output"] == "sales_copy_with_image_slots"
    assert policy["template"] == "story_v1"
    assert "DESCRIPTION TEMPLATE OVERRIDE (story_v1)" in prompt
    assert "{{IMAGE:1}}" in prompt
    assert "German" in prompt


def test_fields_prompt_keeps_plain_copy_for_vevor_supplier_template():
    request = ListingPreparationRequest(
        "EBAY_FR",
        _source(),
        CategoryCandidate("123", "Fans", ("Home", "Fans"), True),
        (AspectDefinition("Brand", True, "FREE_TEXT", "SINGLE", (), 65),),
        description_template="vevor_supplier_v1",
    )

    prompt = render_chat_prompt(listing_fields_prompt_contract(request))
    policy = listing_fields_prompt_contract(request).input_payload["description_policy"]

    assert policy["llm_output"] == "plain_factual_text_only"
    assert policy["template"] == "vevor_supplier_v1"
    assert "DESCRIPTION TEMPLATE OVERRIDE (vevor_supplier_v1)" in prompt
    assert "{{IMAGE:1}}" not in prompt
    assert "supplier product description" in prompt


def test_fields_prompt_keeps_plain_copy_for_amazon_homely_template():
    request = ListingPreparationRequest(
        "EBAY_FR",
        _source(),
        CategoryCandidate("123", "Fans", ("Home", "Fans"), True),
        (AspectDefinition("Brand", True, "FREE_TEXT", "SINGLE", (), 65),),
        description_template="amazon_homely_v1",
    )

    prompt = render_chat_prompt(listing_fields_prompt_contract(request))
    policy = listing_fields_prompt_contract(request).input_payload["description_policy"]

    assert policy["llm_output"] == "plain_factual_text_only"
    assert policy["template"] == "amazon_homely_v1"
    assert "DESCRIPTION TEMPLATE OVERRIDE (amazon_homely_v1)" in prompt
    assert "{{IMAGE:1}}" not in prompt


def test_fields_prompt_injects_title_dimension_triplet_into_source_facts():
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
            AspectDefinition("Breite", True, "FREE_TEXT", "SINGLE", ()),
            AspectDefinition("Höhe", True, "FREE_TEXT", "SINGLE", ()),
            AspectDefinition("Härtegrad", True, "SELECTION_ONLY", "SINGLE", ("Weich", "Mittel", "Hart")),
        ),
    )

    contract = listing_fields_prompt_contract(request)
    prompt = render_chat_prompt(contract)
    facts = contract.input_payload["source"]["facts"]
    inferred = contract.input_payload["inferred_dimension_facts"]

    assert inferred == {"Länge": "2032 mm", "Breite": "991 mm", "Höhe": "89 mm"}
    assert facts["Länge"] == "2032 mm"
    assert facts["Breite"] == "991 mm"
    assert facts["Höhe"] == "89 mm"
    assert facts["brand"] == "VEVOR"
    assert "contiguous size triplet" in prompt
    assert '"Länge": "2032 mm"' in prompt
    assert request.source.facts == {"brand": "VEVOR"}


def test_fields_correction_prompt_recalls_issues_and_previous_json():
    from projects.seller_workspace.services.ebay.llm.prompt_contracts import render_fields_correction_prompt

    previous = {"title": "x" * 82, "description": "Table", "aspects": [], "images": [], "primary_image": ""}
    issues = [
        {
            "code": "title_too_long",
            "field": "title",
            "message": "the title is 82 characters; eBay allows at most 80",
        }
    ]

    followup = render_fields_correction_prompt(previous, issues)
    recalled = render_fields_correction_prompt(previous, issues, original_prompt="EBAY LISTING WORKFLOW - FIELDS")

    assert "VALIDATION FAILED" in followup
    assert "JSON syntax is valid" in followup
    assert "title_too_long" in followup
    assert "x" * 82 in followup
    assert followup.startswith("VALIDATION FAILED")
    assert recalled.startswith("EBAY LISTING WORKFLOW - FIELDS")
    assert "---" in recalled
    assert "shorten the title to at most 80" in recalled


def test_category_correction_prompt_asks_for_candidate_id_only():
    from projects.seller_workspace.services.ebay.llm.prompt_contracts import render_category_correction_prompt

    previous = {
        "selected_category_id": "179511",
        "reason": "Wagenheber",
        "evidence": "VEVOR Pneumatischer Wagenheber",
    }
    issues = [
        {
            "code": "category_not_candidate",
            "field": "selected_category_id",
            "message": "the selected category was not supplied as a candidate",
        }
    ]

    followup = render_category_correction_prompt(previous, issues)

    assert "VALIDATION FAILED" in followup
    assert "category_not_candidate" in followup
    assert "179511" in followup
    assert "Do not return a FIELDS object" in followup
    assert "refined_query" in followup


def test_wrong_schema_correction_prompt_rejects_category_json_for_fields():
    from projects.seller_workspace.services.ebay.llm.prompt_contracts import render_wrong_schema_correction_prompt

    previous = {
        "selected_category_id": "179511",
        "reason": "Wagenheber",
        "evidence": "VEVOR Pneumatischer Wagenheber Triple Bag Air Jack 3 t",
    }

    followup = render_wrong_schema_correction_prompt(previous, expected="fields")

    assert "WRONG JSON SCHEMA" in followup
    assert "selected_category_id" in followup
    assert "FIELDS JSON object" in followup


def test_fields_prompt_compares_live_listing_and_always_rewrites_description():
    request = ListingPreparationRequest(
        "EBAY_FR",
        _source(),
        CategoryCandidate("123", "Fans", ("Home", "Fans"), True),
        (AspectDefinition("Brand", True, "FREE_TEXT", "SINGLE", (), 65),),
        description_template="none",
        existing_listing={
            "title": "Old fan title",
            "description": "Short live description",
            "images": ["https://i.ebayimg.com/old.jpg"],
            "aspects": [{"name": "Brand", "value": "ACME"}],
            "category_id": "123",
            "category_name": "Fans",
        },
    )

    prompt = render_chat_prompt(listing_fields_prompt_contract(request))

    assert "REGENERATE EXISTING LISTING" in prompt
    assert "CURRENT LIVE LISTING" in prompt
    assert "Old fan title" in prompt
    assert "Always write a complete new description" in prompt
    assert "the title must sell" in prompt
    assert "DEFAULT VALUES" in prompt
    assert '"purpose": "regenerate"' in prompt
    assert '"always_rewrite": true' in prompt
    assert '"title": "Old fan title"' in prompt
    assert '"value": "ACME"' in prompt
    assert '"evidence": "ACME"' in prompt
