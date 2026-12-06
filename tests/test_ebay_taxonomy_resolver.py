import sqlite3

from projects.seller_workspace.services.ebay.listing.schema import (
    TAXONOMY_CACHE_SCHEMA,
    apply_listing_schema_change,
    initialize_taxonomy_aspect_max_length_schema,
    initialize_taxonomy_cache_schema,
)
from projects.seller_workspace.services.ebay.taxonomy.repository import (
    CategoryTreeMetadata,
    TaxonomyCategoryRecord,
    TaxonomyRepository,
)
from projects.seller_workspace.services.ebay.taxonomy.resolver import (
    NEGATIVE_QUERY_TTL_SECONDS,
    TREE_METADATA_TTL_SECONDS,
    LazyTaxonomyResolver,
)


class Client:
    def __init__(self, suggestions=None):
        self.calls = []
        self.suggestions = suggestions if suggestions is not None else [suggestion()]

    def get_default_tree(self, marketplace_id):
        self.calls.append(("tree", marketplace_id))
        return {"categoryTreeId": "71", "categoryTreeVersion": "2026-08"}

    def get_category_suggestions(self, tree_id, query):
        self.calls.append(("suggestions", tree_id, query))
        return {
            "categoryTreeId": tree_id,
            "categoryTreeVersion": "2026-08",
            "categorySuggestions": self.suggestions,
        }

    def get_category_subtree(self, tree_id, category_id):
        self.calls.append(("subtree", tree_id, category_id))
        return {
            "categoryTreeId": tree_id,
            "categoryTreeVersion": "2026-08",
            "categorySubtreeNode": {
                "category": {"categoryId": category_id, "categoryName": "Confirmed leaf"},
                "categoryTreeNodeLevel": 3,
                "leafCategoryTreeNode": True,
            },
        }

    def get_expired_categories(self, tree_id, category_ids):
        self.calls.append(("expired", tree_id, category_ids))
        return {
            "categoryTreeId": tree_id,
            "categoryTreeVersion": "2026-08",
            "expiredCategoryIds": [category_ids[0]],
        }

    def get_category_aspects(self, tree_id, category_id):
        self.calls.append(("aspects", tree_id, category_id))
        return {
            "aspects": [
                {
                    "localizedAspectName": "Brand",
                    "aspectConstraint": {
                        "aspectRequired": True,
                        "aspectUsage": "RECOMMENDED",
                        "aspectDataType": "STRING",
                        "aspectMode": "SELECTION_ONLY",
                        "itemToAspectCardinality": "SINGLE",
                        "aspectEnabledForVariations": False,
                        "aspectMaxLength": 65,
                    },
                    "aspectValues": [
                        {"localizedValue": "Nike"},
                        {"localizedValue": "Adidas"},
                        {"localizedValue": "Nike"},
                    ],
                },
                {
                    "localizedAspectName": "Style",
                    "aspectConstraint": {
                        "aspectRequired": False,
                        "aspectUsage": "OPTIONAL",
                        "aspectDataType": "STRING",
                        "aspectMode": "FREE_TEXT",
                        "itemToAspectCardinality": "MULTI",
                    },
                    "aspectValues": [
                        {"localizedValue": "Suggested free text"},
                    ],
                },
            ]
        }


def suggestion():
    return {
        "category": {"categoryId": "15709", "categoryName": "Trainers"},
        "categoryTreeNodeAncestors": [
            {"categoryId": "93427", "categoryName": "Men's Shoes"},
            {"categoryId": "11450", "categoryName": "Clothes, Shoes & Accessories"},
        ],
    }


def resolver(tmp_path, client, now):
    database = tmp_path / "database.db"
    initialize_taxonomy_cache_schema(database=database, backup_dir=tmp_path / "backups")
    return LazyTaxonomyResolver(TaxonomyRepository(database), client, clock=lambda: now[0])


def test_aspect_max_length_migration_invalidates_only_old_aspect_cache(tmp_path):
    database = tmp_path / "legacy.db"
    legacy_schema = TAXONOMY_CACHE_SCHEMA.replace(
        "    maxLength INTEGER NOT NULL DEFAULT 65 CHECK(maxLength > 0),\n",
        "",
    )
    apply_listing_schema_change(
        "legacy-taxonomy-cache",
        legacy_schema,
        database=database,
        backup_dir=tmp_path / "backups",
    )
    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT INTO ebayTaxonomyAspectCaches VALUES (?, ?, ?, ?)",
            ("EBAY_FR", "123", "v1", 1000),
        )
        conn.execute(
            """
            INSERT INTO ebayTaxonomyCategoryAspects (
                marketplaceId, categoryId, categoryTreeVersion, name,
                required, usage, dataType, mode, cardinality,
                allowedValuesJson, variationSpecific, cachedAt
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ("EBAY_FR", "123", "v1", "Caractéristiques", 0, "OPTIONAL", "STRING",
             "FREE_TEXT", "SINGLE", "[]", 0, 1000),
        )

    result = initialize_taxonomy_aspect_max_length_schema(
        database=database,
        backup_dir=tmp_path / "backups",
    )

    assert result.backup_path is not None and result.backup_path.exists()
    with sqlite3.connect(database) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(ebayTaxonomyCategoryAspects)")}
        assert "maxLength" in columns
        assert conn.execute("SELECT COUNT(*) FROM ebayTaxonomyCategoryAspects").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM ebayTaxonomyAspectCaches").fetchone()[0] == 0


def test_cold_lookup_uses_two_calls_then_warm_lookup_uses_zero(tmp_path):
    now = [1000.0]
    client = Client()
    service = resolver(tmp_path, client, now)

    first = service.get_category_candidates("EBAY_FR", "  Running   Shoes ")
    second = service.get_category_candidates("EBAY_FR", "running shoes")

    assert first == second
    assert first[0].category_id == "15709"
    assert first[0].path == ("Clothes, Shoes & Accessories", "Men's Shoes", "Trainers")
    assert client.calls == [
        ("tree", "EBAY_FR"),
        ("suggestions", "71", "running shoes"),
    ]
    stats = service.repository.get_cache_stats("EBAY_FR")[0]
    assert [(counter.operation, counter.call_count) for counter in stats.api_calls] == [
        ("category_suggestions", 1),
        ("default_tree", 1),
    ]


def test_complete_local_tree_ranks_candidates_without_any_ebay_call(tmp_path):
    now = [1000.0]
    client = Client()
    service = resolver(tmp_path, client, now)
    service.repository.save_tree_metadata(
        CategoryTreeMetadata("EBAY_DE", "77", "v1", 1)
    )
    service.repository.replace_complete_tree_categories(
        "EBAY_DE",
        "v1",
        (
            TaxonomyCategoryRecord("0", None, "Root", ("Root",), 0, False),
            TaxonomyCategoryRecord(
                "100", "0", "Rohrbieger", ("Werkzeuge", "Rohrbieger"), 2, True
            ),
            TaxonomyCategoryRecord(
                "200", "0", "Heizgeräte", ("Haus", "Heizgeräte"), 2, True
            ),
            TaxonomyCategoryRecord(
                "300", "0", "Sonstige", ("Werkzeuge", "Sonstige"), 2, True
            ),
        ),
        1,
    )

    matches = service.get_local_category_candidates(
        "EBAY_DE",
        title="VEVOR Hydraulischer Rohrbieger 12 t für Kupferrohre",
        supplier_heading="Hydraulische Rohrbiegemaschine mit sechs Matrizen",
        description="Biegt Rohre aus Kupfer und Aluminium.",
        current_category_id="300",
        limit=3,
    )

    assert matches[0].category.category_id == "300"
    assert matches[1].category.category_id == "100"
    assert "rohrbieger" in matches[1].matched_terms
    assert {match.category.category_id for match in matches} == {"100", "300"}
    assert client.calls == []


def test_local_tree_recalls_inflected_hot_air_gun_and_wall_chaser_alias(tmp_path):
    service = resolver(tmp_path, Client(), [1000.0])
    service.repository.save_tree_metadata(
        CategoryTreeMetadata("EBAY_DE", "77", "v1", 1)
    )
    service.repository.replace_complete_tree_categories(
        "EBAY_DE",
        "v1",
        (
            TaxonomyCategoryRecord("0", None, "Root", ("Root",), 0, False),
            TaxonomyCategoryRecord(
                "66797", "0", "Heißluftpistolen",
                ("Heimwerker", "Elektrowerkzeuge", "Heißluftpistolen"), 3, True,
            ),
            TaxonomyCategoryRecord(
                "260171", "0", "Betonsägen",
                ("Heimwerker", "Elektrowerkzeuge", "Sägen", "Betonsägen"), 4, True,
            ),
            TaxonomyCategoryRecord(
                "260222", "0", "Beton-, Fliesen- & Mauerwerkzeuge",
                ("Heimwerker", "Handwerkzeuge", "Beton-, Fliesen- & Mauerwerkzeuge"), 3, True,
            ),
        ),
        1,
    )

    hot_air = service.get_local_category_candidates(
        "EBAY_DE",
        title="VEVOR Kunststoff Schweißgerät 1600 W PVC Heißluftpistole",
        current_category_id="260222",
        limit=3,
    )
    wall_chaser = service.get_local_category_candidates(
        "EBAY_DE",
        title="VEVOR Mauernutfräse 4800 W für Beton und Ziegel",
        current_category_id="260222",
        limit=3,
    )

    assert hot_air[0].category.category_id == "260222"  # current is always shown first
    assert hot_air[1].category.category_id == "66797"
    assert hot_air[1].score > 35
    assert wall_chaser[0].category.category_id == "260222"
    assert wall_chaser[1].category.category_id == "260171"
    assert wall_chaser[1].score > 100


def test_short_suggestion_cannot_overwrite_complete_tree_path(tmp_path):
    now = [1000.0]
    service = resolver(tmp_path, Client(), now)
    service.repository.save_tree_metadata(
        CategoryTreeMetadata("EBAY_DE", "77", "v1", 1)
    )
    complete = TaxonomyCategoryRecord(
        "100", "10", "Rohrbieger",
        ("Root", "Business & Industrie", "Rohrbieger"), 2, True,
    )
    service.repository.replace_complete_tree_categories(
        "EBAY_DE", "v1",
        (
            TaxonomyCategoryRecord("0", None, "Root", ("Root",), 0, False),
            complete,
        ),
        1,
    )

    service.repository.save_query_and_categories(
        "EBAY_DE", "rohrbieger", "v1",
        (TaxonomyCategoryRecord("100", None, "Rohrbieger", ("Rohrbieger",), 1, True),),
        ("100",), 2,
    )

    category = service.repository.get_category("EBAY_DE", "v1", "100")
    assert category is not None
    assert category.path == ("Root", "Business & Industrie", "Rohrbieger")


def test_expired_tree_ttl_checks_version_without_repeating_suggestions(tmp_path):
    now = [1000.0]
    client = Client()
    service = resolver(tmp_path, client, now)
    service.get_category_candidates("EBAY_FR", "running shoes")

    now[0] += TREE_METADATA_TTL_SECONDS + 1
    service.get_category_candidates("EBAY_FR", "running shoes")

    assert client.calls == [
        ("tree", "EBAY_FR"),
        ("suggestions", "71", "running shoes"),
        ("tree", "EBAY_FR"),
    ]


def test_negative_cache_avoids_repeated_empty_suggestion_calls(tmp_path):
    now = [1000.0]
    client = Client(suggestions=[])
    service = resolver(tmp_path, client, now)

    assert service.get_category_candidates("EBAY_FR", "unknown product") == ()
    assert service.get_category_candidates("EBAY_FR", "unknown product") == ()
    assert len(client.calls) == 2

    now[0] += NEGATIVE_QUERY_TTL_SECONDS + 1
    assert service.get_category_candidates("EBAY_FR", "unknown product") == ()
    assert len(client.calls) == 3


def test_suggested_leaf_confirmation_is_local_but_unknown_category_uses_subtree(tmp_path):
    now = [1000.0]
    client = Client()
    service = resolver(tmp_path, client, now)
    service.get_category_candidates("EBAY_FR", "running shoes")

    known = service.confirm_category_leaf("EBAY_FR", "15709")
    assert known.name == "Trainers"
    assert not any(call[0] == "subtree" for call in client.calls)

    unknown = service.confirm_category_leaf("EBAY_FR", "99999")
    assert unknown.leaf is True
    assert client.calls[-1] == ("subtree", "71", "99999")


def test_mapping_requires_two_explicit_validations_and_current_tree(tmp_path):
    now = [1000.0]
    client = Client()
    service = resolver(tmp_path, client, now)
    category = service.confirm_category_leaf("EBAY_FR", "15280")
    metadata = service.repository.get_tree_metadata("EBAY_FR")
    assert metadata is not None

    first = service.repository.validate_category_mapping(
        "amazon", "tapis de course", "EBAY_FR", category.category_id,
        metadata.category_tree_version, 1001,
    )
    assert first.validated_count == 1
    assert service.get_validated_category_mapping("amazon", "Tapis   de course", "EBAY_FR") is None

    second = service.repository.validate_category_mapping(
        "amazon", "tapis de course", "EBAY_FR", category.category_id,
        metadata.category_tree_version, 1002,
    )
    mapped = service.get_validated_category_mapping("amazon", "Tapis   de course", "EBAY_FR")

    assert second.validated_count == 2
    assert mapped == category
    assert not any(call[0] == "suggestions" for call in client.calls)


def test_mapping_conflict_resets_validation_confidence(tmp_path):
    now = [1000.0]
    service = resolver(tmp_path, Client(), now)
    first = service.confirm_category_leaf("EBAY_FR", "15280")
    second = service.confirm_category_leaf("EBAY_FR", "99999")
    metadata = service.repository.get_tree_metadata("EBAY_FR")
    assert metadata is not None
    for validated_at in (1001, 1002):
        service.repository.validate_category_mapping(
            "amazon", "tapis de course", "EBAY_FR", first.category_id,
            metadata.category_tree_version, validated_at,
        )

    changed = service.repository.validate_category_mapping(
        "amazon", "tapis de course", "EBAY_FR", second.category_id,
        metadata.category_tree_version, 1003,
    )

    assert changed.category_id == "99999"
    assert changed.validated_count == 1
    assert service.get_validated_category_mapping("amazon", "tapis de course", "EBAY_FR") is None


def test_expired_category_is_removed_with_queries_that_reference_it(tmp_path):
    now = [1000.0]
    client = Client()
    service = resolver(tmp_path, client, now)
    assert service.get_category_candidates("EBAY_FR", "running shoes")[0].category_id == "15709"
    assert service.get_or_refresh_category_aspects("EBAY_FR", "15709")

    assert service.invalidate_expired_categories("EBAY_FR", ("15709", "99999")) == ("15709",)
    assert client.calls[-1] == ("expired", "71", ("15709", "99999"))
    metadata = service.repository.get_tree_metadata("EBAY_FR")
    assert metadata is not None
    assert service.repository.get_category("EBAY_FR", metadata.category_tree_version, "15709") is None
    assert service.repository.get_query("EBAY_FR", "running shoes", metadata.category_tree_version) is None
    assert service.repository.get_category_aspects("EBAY_FR", metadata.category_tree_version, "15709") is None

    service.get_category_candidates("EBAY_FR", "running shoes")
    assert [call[0] for call in client.calls].count("suggestions") == 2


def test_expired_category_response_rejects_unrequested_ids(tmp_path):
    now = [1000.0]
    client = Client()
    client.get_expired_categories = lambda tree_id, category_ids: {
        "categoryTreeId": tree_id,
        "categoryTreeVersion": "2026-08",
        "expiredCategoryIds": ["unexpected"],
    }
    service = resolver(tmp_path, client, now)

    from projects.seller_workspace.services.ebay.listing.models import ListingContractError

    try:
        service.invalidate_expired_categories("EBAY_FR", ("15709",))
    except ListingContractError as exc:
        assert "not requested" in str(exc)
    else:
        raise AssertionError("an unexpected expired category must be rejected")


def test_category_aspects_remain_cached_while_tree_version_is_unchanged(tmp_path):
    now = [1000.0]
    client = Client()
    service = resolver(tmp_path, client, now)
    service.get_category_candidates("EBAY_FR", "running shoes")

    first = service.get_or_refresh_category_aspects("EBAY_FR", "15709")
    second = service.get_or_refresh_category_aspects("EBAY_FR", "15709")

    assert first == second
    assert first[0].name == "Brand"
    assert first[0].required is True
    assert first[0].mode == "SELECTION_ONLY"
    assert first[0].cardinality == "SINGLE"
    assert first[0].allowed_values == ("Nike", "Adidas")
    assert first[0].max_length == 65
    assert first[0].usage == "RECOMMENDED"
    assert first[0].data_type == "STRING"
    assert first[0].variation_specific is False
    assert first[1].mode == "FREE_TEXT"
    assert first[1].allowed_values == ()
    assert first[1].max_length == 65
    assert [call[0] for call in client.calls].count("aspects") == 1
    with sqlite3.connect(service.repository.database) as conn:
        stored = conn.execute("""
            SELECT required, usage, dataType, mode, cardinality, maxLength,
                   allowedValuesJson, variationSpecific
            FROM ebayTaxonomyCategoryAspects
            WHERE marketplaceId = 'EBAY_FR' AND categoryId = '15709'
              AND name = 'Brand'
            """).fetchone()
    assert stored == (
        1,
        "RECOMMENDED",
        "STRING",
        "SELECTION_ONLY",
        "SINGLE",
        65,
        '["Nike", "Adidas"]',
        0,
    )

    now[0] += TREE_METADATA_TTL_SECONDS + 1
    assert service.get_or_refresh_category_aspects("EBAY_FR", "15709") == first
    assert [call[0] for call in client.calls].count("aspects") == 1

    stats = service.repository.get_cache_stats("EBAY_FR")[0]
    counters = {counter.operation: counter.call_count for counter in stats.api_calls}
    assert counters["category_aspects"] == 1


def test_empty_category_aspects_are_cached_without_repeated_calls(tmp_path):
    now = [1000.0]
    client = Client()
    client.get_category_aspects = lambda tree_id, category_id: client.calls.append(
        ("aspects", tree_id, category_id)
    ) or {"aspects": []}
    service = resolver(tmp_path, client, now)
    service.get_category_candidates("EBAY_FR", "running shoes")

    assert service.get_or_refresh_category_aspects("EBAY_FR", "15709") == ()
    assert service.get_or_refresh_category_aspects("EBAY_FR", "15709") == ()
    assert [call[0] for call in client.calls].count("aspects") == 1


def test_tree_version_change_fetches_a_new_aspect_snapshot(tmp_path):
    now = [1000.0]

    class VersionedClient(Client):
        version = "2026-08"

        def get_default_tree(self, marketplace_id):
            self.calls.append(("tree", marketplace_id))
            return {"categoryTreeId": "71", "categoryTreeVersion": self.version}

        def get_category_subtree(self, tree_id, category_id):
            payload = super().get_category_subtree(tree_id, category_id)
            payload["categoryTreeVersion"] = self.version
            return payload

    client = VersionedClient()
    service = resolver(tmp_path, client, now)
    first = service.get_or_refresh_category_aspects("EBAY_FR", "15709")

    client.version = "2026-09"
    now[0] += TREE_METADATA_TTL_SECONDS + 1
    second = service.get_or_refresh_category_aspects("EBAY_FR", "15709")

    assert second == first
    assert [call[0] for call in client.calls].count("aspects") == 2
    with sqlite3.connect(service.repository.database) as conn:
        versions = conn.execute(
            """SELECT DISTINCT categoryTreeVersion
               FROM ebayTaxonomyCategoryAspects
               WHERE marketplaceId='EBAY_FR' AND categoryId='15709'
               ORDER BY categoryTreeVersion"""
        ).fetchall()
    assert versions == [("2026-08",), ("2026-09",)]


def test_metadata_error_invalidates_aspects_and_retries_exactly_once(tmp_path):
    class MetadataError(RuntimeError):
        pass

    now = [1000.0]
    client = Client()
    service = resolver(tmp_path, client, now)
    service.get_category_candidates("EBAY_FR", "running shoes")
    attempts = []

    def operation(aspects):
        attempts.append(aspects)
        if len(attempts) == 1:
            raise MetadataError("stale aspect metadata")
        return aspects[0].name

    result = service.run_with_category_aspects_retry(
        "EBAY_FR",
        "15709",
        operation,
        is_metadata_error=lambda exc: isinstance(exc, MetadataError),
    )

    assert result == "Brand"
    assert len(attempts) == 2
    assert [call[0] for call in client.calls].count("aspects") == 2


def test_metadata_retry_does_not_hide_second_failure_or_retry_other_errors(tmp_path):
    class MetadataError(RuntimeError):
        pass

    now = [1000.0]
    client = Client()
    service = resolver(tmp_path, client, now)
    service.get_category_candidates("EBAY_FR", "running shoes")
    attempts = []

    def always_fails(aspects):
        attempts.append(aspects)
        raise MetadataError("still stale")

    try:
        service.run_with_category_aspects_retry(
            "EBAY_FR",
            "15709",
            always_fails,
            is_metadata_error=lambda exc: isinstance(exc, MetadataError),
        )
    except MetadataError:
        pass
    else:
        raise AssertionError("the second metadata error must be propagated")
    assert len(attempts) == 2
    assert [call[0] for call in client.calls].count("aspects") == 2

    def unrelated_error(aspects):
        raise ValueError("business validation failed")

    try:
        service.run_with_category_aspects_retry(
            "EBAY_FR",
            "15709",
            unrelated_error,
            is_metadata_error=lambda exc: isinstance(exc, MetadataError),
        )
    except ValueError as exc:
        assert "business validation" in str(exc)
    else:
        raise AssertionError("a non-metadata error must be propagated")
    assert [call[0] for call in client.calls].count("aspects") == 2
