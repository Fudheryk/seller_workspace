from projects.seller_workspace.services.ebay.listing.models import AspectDefinition, CategoryCandidate
from projects.seller_workspace.services.ebay.listing.optimization_validation import (
    canonicalize_optimization_changes,
    validate_optimization_changes,
)


def test_title_and_required_selection_are_validated():
    source = {
        "title": "Ancien titre",
        "categoryId": "123",
        "descriptionHtml": "Produit atelier",
        "aspects": {},
    }
    definitions = (
        AspectDefinition("Marque", True, "SELECTION_ONLY", "SINGLE", ("VEVOR",)),
    )

    validation = validate_optimization_changes(
        source,
        {"title": "Trop court", "aspects": {"Marque": ["Autre"]}},
        CategoryCandidate("123", "Outils", ("Outils",), True),
        definitions,
    )

    assert "title_below_60_characters" in validation["blockingErrors"]
    assert "aspect_value_not_allowed:Marque:Autre" in validation["blockingErrors"]
    assert validation["valid"] is False


def test_heater_policy_overrides_model_category_and_vehicle_wording():
    source = {
        "title": "VEVOR Chauffage diesel autonome 8 kW",
        "categoryId": "20613",
        "descriptionHtml": "Chauffage autonome",
        "aspects": {},
    }

    validation = validate_optimization_changes(
        source,
        {
            "title": "VEVOR Chauffage diesel 8 kW pour camion camping car avec télécommande",
            "categoryId": "999",
        },
        CategoryCandidate("999", "Pièces auto", ("Auto", "Pièces"), True),
        (),
    )

    assert "heater_category_required:20613" in validation["blockingErrors"]
    assert any("heater_vehicle_reference_forbidden:title" in value for value in validation["blockingErrors"])


def test_powered_product_cannot_be_recategorized_as_a_hand_tool():
    validation = validate_optimization_changes(
        {
            "title": "VEVOR Mauernutfräse 4800 W für Beton und Ziegel",
            "categoryId": "124427",
            "descriptionHtml": "Elektrische Mauernutfräse für Beton",
            "aspects": {},
        },
        {"categoryId": "260222"},
        CategoryCandidate(
            "260222", "Beton-, Fliesen- & Mauerwerkzeuge",
            ("Heimwerker", "Werkzeuge", "Handwerkzeuge", "Beton-, Fliesen- & Mauerwerkzeuge"),
            True,
        ),
        (),
    )

    assert (
        "powered_product_cannot_move_to_hand_tools"
        in validation["blockingErrors"]
    )


def test_description_update_is_always_forbidden():
    validation = validate_optimization_changes(
        {"title": "Titre actuel", "categoryId": "123", "aspects": {}},
        {"description": "Nouvelle description"},
        CategoryCandidate("123", "Outils", ("Outils",), True),
        (),
    )

    assert "field_update_forbidden:description" in validation["blockingErrors"]


def test_title_cannot_remove_brand_or_regress_below_target():
    validation = validate_optimization_changes(
        {
            "title": "VEVOR Hundetreppe Auto 5 Stufen faltbar rutschfest bis 68 kg Aluminium",
            "categoryId": "123",
            "aspects": {"Marke": ["VEVOR"]},
        },
        {"title": "Hundetreppe 5 Stufen klappbar rutschfeste Oberfläche bis 68 kg"},
        CategoryCandidate("123", "Rampen", ("Tierbedarf", "Rampen"), True),
        (),
    )

    assert "title_regresses_below_70_characters" in validation["blockingErrors"]
    assert "title_removes_existing_brand:VEVOR" in validation["blockingErrors"]


def test_cosmetic_title_rewrite_is_blocked():
    validation = validate_optimization_changes(
        {
            "title": "VEVOR Künstlicher Weihnachtsbaum 1,83 m 1250 Zweigspitzen PVC Grün",
            "categoryId": "123",
            "aspects": {"Marke": ["VEVOR"]},
        },
        {"title": "VEVOR Künstlicher Weihnachtsbaum 1,83 m, 1250 PVC-Zweigspitzen, grün"},
        CategoryCandidate("123", "Bäume", ("Weihnachten", "Bäume"), True),
        (),
    )

    assert "title_change_is_cosmetic_only" in validation["blockingErrors"]


def test_shorter_title_is_allowed_when_still_on_target_and_informative():
    validation = validate_optimization_changes(
        {
            "title": "VEVOR Katzenklappe Fenster 787-914 mm Aluminium Glas Schwarz 4-Wege-Verschluss",
            "categoryId": "123",
            "aspects": {"Marke": ["VEVOR"]},
        },
        {"title": "VEVOR Katzenklappe Fenster 787-914 mm Aluminium Glas 4-Wege-Magnetverschluss"},
        CategoryCandidate("123", "Katzenklappen", ("Tierbedarf", "Katzenklappen"), True),
        (),
    )

    assert validation["blockingErrors"] == []


def test_commerce_unit_metadata_cannot_be_inferred_from_physical_weight():
    validation = validate_optimization_changes(
        {
            "title": "VEVOR Rasenlüfter 5,45 kg mit 42 Spikes und 152 cm Griff",
            "categoryId": "123",
            "aspects": {"Gewicht": ["5,45 kg"]},
        },
        {"aspects": {"Maßeinheit": ["kg"]}},
        CategoryCandidate("123", "Rasenlüfter", ("Garten", "Rasenlüfter"), True),
        (AspectDefinition(
            "Maßeinheit", False, "SELECTION_ONLY", "SINGLE", ("kg", "Einheit"),
        ),),
    )

    assert (
        "commerce_unit_aspect_change_forbidden:Maßeinheit"
        in validation["blockingErrors"]
    )


def test_noop_changes_are_removed_before_persistence():
    source = {
        "title": "VEVOR Rasenlüfter 42 Spikes",
        "categoryId": "123",
        "aspects": {"Marke": ["VEVOR"], "Material": ["Eisen"]},
    }

    assert canonicalize_optimization_changes(source, {
        "title": "VEVOR Rasenlüfter 42 Spikes",
        "categoryId": "123",
        "aspects": {"Marke": ["VEVOR"], "Breite": ["410 mm"]},
    }) == {"aspects": {"Breite": ["410 mm"]}}
    assert canonicalize_optimization_changes(source, {"aspects": {}}) == {}


def test_explicit_aspect_deletion_is_not_removed_as_a_noop():
    source = {"aspects": {"Material": ["Eisen"]}}

    assert canonicalize_optimization_changes(
        source, {"aspects": {"Material": []}},
    ) == {"aspects": {"Material": []}}


def test_existing_physical_commerce_unit_is_flagged_for_human_review():
    validation = validate_optimization_changes(
        {
            "title": "VEVOR Hydraulische Abdrückpumpe 6,06 L",
            "categoryId": "123",
            "aspects": {"Anzahl der Einheiten": ["1"], "Maßeinheit": ["L"]},
        },
        {},
        CategoryCandidate("123", "Abdrückpumpen", ("Pumpen", "Abdrückpumpen"), True),
        (),
    )

    assert (
        "commerce_unit_existing_requires_review:Maßeinheit:L"
        in validation["warnings"]
    )


def test_title_cannot_add_an_unqualified_mass_value():
    source = {
        "title": "Doppelte Gardinenstangen VEVOR 183-366 cm Schwarz Stahl Eisen",
        "categoryId": "123",
        "aspects": {"Marke": ["VEVOR"]},
    }
    validation = validate_optimization_changes(
        source,
        {"title": "VEVOR Doppelte Gardinenstangen 183-366 cm Schwarz Stahl Eisen 13,6 kg"},
        CategoryCandidate("123", "Gardinenstangen", ("Wohnen", "Gardinenstangen"), True),
        (),
    )

    assert "title_adds_unqualified_mass_value" in validation["blockingErrors"]


def test_title_can_add_an_explicit_load_capacity():
    source = {
        "title": "Doppelte Gardinenstangen VEVOR 183-366 cm Schwarz Stahl Eisen",
        "categoryId": "123",
        "aspects": {"Marke": ["VEVOR"]},
    }
    validation = validate_optimization_changes(
        source,
        {"title": "VEVOR Doppelte Gardinenstange 183-366 cm Schwarz Stahl 13,6 kg Tragkraft"},
        CategoryCandidate("123", "Gardinenstangen", ("Wohnen", "Gardinenstangen"), True),
        (),
    )

    assert "title_adds_unqualified_mass_value" not in validation["blockingErrors"]


def test_maximum_aspect_cannot_be_replaced_with_an_operating_range():
    validation = validate_optimization_changes(
        {
            "title": "VEVOR Gartenpumpe mit Manometer und Doppelventil",
            "categoryId": "123",
            "aspects": {"Maximale Betriebstemperatur": ["50 °C"]},
        },
        {"aspects": {"Maximale Betriebstemperatur": ["0-50 °C"]}},
        CategoryCandidate("123", "Pumpen", ("Garten", "Pumpen"), True),
        (AspectDefinition(
            "Maximale Betriebstemperatur", False, "FREE_TEXT", "SINGLE", (),
        ),),
    )

    assert (
        "bounded_aspect_contains_range:Maximale Betriebstemperatur"
        in validation["blockingErrors"]
    )


def test_title_cannot_drop_an_existing_working_width_for_other_dimensions():
    validation = validate_optimization_changes(
        {
            "title": "VEVOR Kompoststreuer 75 Liter Stahlwalze 61 cm Arbeitsbreite Rasenstreuer",
            "categoryId": "123",
            "aspects": {"Marke": ["VEVOR"]},
        },
        {"title": "VEVOR Kompoststreuer 75 Liter Stahlwalze 60 x 40 cm Trommel Rasenstreuer"},
        CategoryCandidate("123", "Streuwagen", ("Garten", "Streuwagen"), True),
        (),
    )

    assert any(
        error.startswith("title_removes_existing_measurement:61cm")
        for error in validation["blockingErrors"]
    )


def test_title_dimension_chain_allows_spacing_around_x_without_losing_decimals():
    validation = validate_optimization_changes(
        {
            "title": "VEVOR Foliengewächshaus 4,48x1,97x1,97 m mit Bewässerung und 8 Fenstern",
            "categoryId": "123",
            "aspects": {"Marke": ["VEVOR"]},
        },
        {
            "title": "VEVOR Foliengewächshaus 4,48 x 1,97 x 1,97 m Bewässerung 6 Düsen 8 Fenster"
        },
        CategoryCandidate("123", "Gewächshäuser", ("Garten", "Gewächshäuser"), True),
        (),
    )

    assert not any(
        error.startswith("title_removes_existing_measurement:")
        for error in validation["blockingErrors"]
    )


def test_suspected_asb_material_typo_is_blocked():
    validation = validate_optimization_changes(
        {"title": "VEVOR Heißwasserspender 3 L", "categoryId": "123", "aspects": {}},
        {"aspects": {"Material": ["Edelstahl", "ASB"]}},
        CategoryCandidate("123", "Heißwasserspender", ("Küche", "Heißwasserspender"), True),
        (AspectDefinition("Material", False, "FREE_TEXT", "MULTI", ()),),
    )

    assert "aspect_value_suspected_typo:Material:ASB" in validation["blockingErrors"]


def test_title_cannot_remove_an_existing_compatible_surface():
    validation = validate_optimization_changes(
        {
            "title": "VEVOR Diamant-Bohrkrone 63,5 mm Nass Trocken Beton Ziegel 241 mm",
            "categoryId": "123",
            "aspects": {"Marke": ["VEVOR"]},
        },
        {"title": "VEVOR Diamant-Bohrkrone 63,5 mm Nass/Trocken Beton 241 mm Kerntiefe"},
        CategoryCandidate("123", "Bohrkronen", ("Werkzeuge", "Bohrkronen"), True),
        (),
    )

    assert "title_removes_material_or_compatibility:ziegel" in validation["blockingErrors"]
