import json

from projects.seller_workspace.services.ebay.listing.models import (
    AspectDefinition,
    CategoryCandidate,
    RankedCategoryCandidate,
)
from projects.seller_workspace.services.ebay.listing.optimization_prompts import (
    build_aspect_prompt,
    build_category_title_prompt,
)


class Taxonomy:
    def __init__(self):
        self.queries = []

    def get_local_category_candidates(self, marketplace_id, **kwargs):
        self.queries.append((marketplace_id, kwargs))
        return (
            RankedCategoryCandidate(
                CategoryCandidate("456", "Étau", ("Outillage", "Étau"), True),
                91.0, ("etau",),
            ),
            RankedCategoryCandidate(
                CategoryCandidate("123", "Outils", ("Maison", "Outils"), True),
                22.0, ("atelier",),
            ),
        )

    def confirm_category_leaf(self, marketplace_id, category_id):
        return CategoryCandidate(category_id, "Cible", ("Outillage", "Cible"), True)

    def get_or_refresh_category_aspects(self, marketplace_id, category_id):
        return (
            AspectDefinition("Marque", True, "SELECTION_ONLY", "SINGLE", ("VEVOR",)),
            AspectDefinition("Pays d'origine", False, "SELECTION_ONLY", "SINGLE", tuple(
                f"Pays {index}" for index in range(150)
            )),
        )


def _batch():
    return {
        "items": [{
            "ebayId": "1",
            "source": {
                "ebayId": "1", "marketplaceId": "EBAY_FR", "categoryId": "123",
                "categoryName": "Outils", "title": "VEVOR Étau atelier",
                "descriptionHtml": "<p>Étau robuste en acier</p>",
                "aspects": {"Marque": ["VEVOR"], "Pays d'origine": ["Pays 1"]},
            },
        }],
    }


def test_first_prompt_uses_candidates_and_forbids_description_write():
    taxonomy = Taxonomy()
    prompt = build_category_title_prompt(_batch(), taxonomy)

    assert '"categoryId":"456"' in prompt
    assert "Description is read-only evidence" in prompt
    assert "Do not return aspects in this pass" in prompt
    assert taxonomy.queries[0][0] == "EBAY_FR"
    assert taxonomy.queries[0][1]["title"] == "VEVOR Étau atelier"
    assert taxonomy.queries[0][1]["supplier_heading"] == "Étau robuste en acier"
    assert taxonomy.queries[0][1]["limit"] == 20
    assert '"localScore":91.0' in prompt
    assert '"categoryNavigation"' in prompt
    assert '"categoryCandidates"' not in prompt
    assert "Preserve an evidenced brand already present" in prompt
    assert "Punctuation, word-order, connector or equivalent-synonym-only rewrites" in prompt
    assert "A category change does not require a title change" in prompt
    payload = json.loads(prompt.split("BATCH\n", 1)[1])
    navigation = payload[0]["categoryNavigation"]
    assert navigation == [
        {
            "level": 1,
            "name": "Outillage",
            "children": [{
                "level": 2, "name": "Étau", "categoryId": "456", "rank": 1,
                "localScore": 91.0, "matchedTerms": ["etau"], "current": False,
            }],
        },
        {
            "level": 1,
            "name": "Maison",
            "children": [{
                "level": 2, "name": "Outils", "categoryId": "123", "rank": 2,
                "localScore": 22.0, "matchedTerms": ["atelier"], "current": True,
            }],
        },
    ]


def test_second_prompt_loads_only_selected_category_aspects_and_compacts_large_values():
    prompt = build_aspect_prompt(
        _batch(),
        {"items": [{"ebayId": "1", "changes": {"categoryId": "456"}}]},
        Taxonomy(),
    )

    payload_text = prompt.split("BATCH\n", 1)[1]
    payload = json.loads(payload_text)
    assert payload["items"][0]["targetCategoryId"] == "456"
    reference = payload["categoryReferences"]["456"]
    assert reference["targetCategory"]["categoryId"] == "456"
    country = next(
        item for item in reference["aspectDefinitions"]
        if item["name"] == "Pays d'origine"
    )
    assert country["allowedValuesOmitted"] == 150
    assert "currentValue" not in country
    assert payload["items"][0]["currentAspects"]["Pays d'origine"] == ["Pays 1"]
    assert "description, images, price" in prompt
    assert "replaces that aspect on eBay" in prompt
    assert "one atomic value per array entry" in prompt
    assert "Never add or modify commerce unit metadata" in prompt


def test_commerce_unit_aspects_are_marked_preserve_only():
    taxonomy = Taxonomy()
    taxonomy.get_or_refresh_category_aspects = lambda *_args: (
        AspectDefinition(
            "Maßeinheit", False, "SELECTION_ONLY", "SINGLE", ("kg", "Einheit"),
        ),
    )
    prompt = build_aspect_prompt(
        _batch(),
        {"items": [{"ebayId": "1", "changes": {"categoryId": "456"}}]},
        taxonomy,
    )
    payload = json.loads(prompt.split("BATCH\n", 1)[1])

    definition = payload["categoryReferences"]["456"]["aspectDefinitions"][0]
    assert definition["optimizationPolicy"] == "PRESERVE_ONLY_DO_NOT_ADD_OR_CHANGE"


def test_second_prompt_distinguishes_components_and_model_compatibility():
    prompt = build_aspect_prompt(
        _batch(),
        {"items": [{"ebayId": "1", "changes": {"categoryId": "456"}}]},
        Taxonomy(),
    )

    assert "material from a valve ball" in prompt
    assert "own model number is not model compatibility" in prompt


def test_second_prompt_rejects_category_outside_server_candidates():
    try:
        build_aspect_prompt(
            _batch(),
            {"items": [{"ebayId": "1", "changes": {"categoryId": "999"}}]},
            Taxonomy(),
        )
    except ValueError as exc:
        assert "not in the server candidate set" in str(exc)
    else:
        raise AssertionError("an out-of-candidate category must be rejected")


def test_second_prompt_preserves_current_category_when_powered_target_is_hand_tools():
    class PoweredTaxonomy(Taxonomy):
        def get_local_category_candidates(self, marketplace_id, **kwargs):
            return (
                RankedCategoryCandidate(
                    CategoryCandidate(
                        "123", "Elektrowerkzeuge",
                        ("Heimwerker", "Elektrowerkzeuge"), True,
                    ),
                    30.0, ("elektrisch",),
                ),
                RankedCategoryCandidate(
                    CategoryCandidate(
                        "456", "Mauerwerkzeuge",
                        ("Heimwerker", "Handwerkzeuge", "Mauerwerkzeuge"), True,
                    ),
                    90.0, ("mauer",),
                ),
            )

    batch = _batch()
    batch["items"][0]["source"]["title"] = "VEVOR Mauernutfräse 4800 W für Beton"
    prompt = build_aspect_prompt(
        batch,
        {"items": [{"ebayId": "1", "changes": {"categoryId": "456"}}]},
        PoweredTaxonomy(),
    )
    payload = json.loads(prompt.split("BATCH\n", 1)[1])

    assert payload["items"][0]["targetCategoryId"] == "123"
    assert payload["items"][0]["firstPassChanges"] == {}
    assert payload["items"][0]["serverCategoryGuard"] == [
        "powered_product_cannot_move_to_hand_tools"
    ]
