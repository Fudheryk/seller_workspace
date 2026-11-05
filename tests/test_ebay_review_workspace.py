from projects.seller_workspace.services.ebay.listing.models import (
    AspectDefinition,
    AspectProposal,
    CanonicalProduct,
    CategoryCandidate,
    CategoryResolution,
    ListingProposal,
    PreparedListingDraft,
)
from projects.seller_workspace.services.ebay.listing.repository import (
    create_listing_draft,
    create_product_source,
    get_listing_draft,
    link_listing_draft_source,
)
from projects.seller_workspace.services.ebay.listing.review_workspace import (
    complete_shop_review_draft,
    get_shop_review_draft,
    reject_shop_review_draft,
)
from projects.seller_workspace.services.ebay.listing.schema import (
    DRAFT_REVIEW_SCHEMA,
    LISTING_PIPELINE_AUDIT_SCHEMA,
    SOURCE_CAPTURE_SCHEMA,
    apply_listing_schema_change,
)
from projects.seller_workspace.tests.sqlite_test_support import ensure_core_parent_tables


class MattressTaxonomy:
    def confirm_category_leaf(self, marketplace_id, category_id):
        assert (marketplace_id, category_id) == ("EBAY_DE", "9")
        return CategoryCandidate("9", "Matratzen", ("Haus", "Matratzen"), True)

    def get_or_refresh_category_aspects(self, marketplace_id, category_id):
        assert (marketplace_id, category_id) == ("EBAY_DE", "9")
        return (
            AspectDefinition("Marke", True, "FREE_TEXT", "SINGLE", ()),
            AspectDefinition("Härtegrad", True, "SELECTION_ONLY", "SINGLE", ("Weich", "Mittel", "Hart")),
        )


def _database(tmp_path):
    database = tmp_path / "review-workspace.db"
    ensure_core_parent_tables(database, shop_ids=(1, 11))
    apply_listing_schema_change(
        "test-review-workspace",
        SOURCE_CAPTURE_SCHEMA + DRAFT_REVIEW_SCHEMA + LISTING_PIPELINE_AUDIT_SCHEMA,
        database=database,
        backup_dir=tmp_path / "backups",
    )
    product = CanonicalProduct(
        "vevor",
        "010632599340",
        "https://www.vevor.de/matratze-p_010632599340",
        "VEVOR japanische Futon-Matratze (2032 x 1372 x 89 mm)",
        "",
        {"brand": "VEVOR", "sku": "BYTTM39INCH326VAO001V0"},
        ("https://img.example/futon.jpg",),
    )
    stored_product = create_product_source(
        {"title": product.title, "html_sha256": "a" * 64},
        product,
        database=database,
    )
    draft = PreparedListingDraft(
        "EBAY_DE",
        "010632599340",
        CategoryResolution("9", "mattress", "Futon-Matratze"),
        ListingProposal(
            product.title,
            "A captured futon.",
            (
                AspectProposal("Marke", "VEVOR", "VEVOR"),
                AspectProposal("Härtegrad", None, None),
            ),
            product.images,
            product.images[0],
        ),
    )
    stored_draft = create_listing_draft(1, draft, database=database)
    link_listing_draft_source(stored_draft.draft_id, stored_product.product_draft_id, database=database)
    return database, stored_draft.draft_id


def test_save_corrections_keeps_haertegrad_without_supplier_evidence(tmp_path):
    database, draft_id = _database(tmp_path)
    taxonomy = MattressTaxonomy()

    before = get_shop_review_draft(1, draft_id, taxonomy, database=database)
    names = [item["name"] for item in before["missingRequiredAspects"]]
    assert names == ["Marke", "Härtegrad", "Herstellernummer"]
    marke = next(item for item in before["missingRequiredAspects"] if item["name"] == "Marke")
    assert marke["currentValue"] == "VEVOR"
    haerte = next(item for item in before["missingRequiredAspects"] if item["name"] == "Härtegrad")
    assert haerte["allowedValues"] == ["Weich", "Mittel", "Hart"]
    assert haerte["currentValue"] is None

    saved = complete_shop_review_draft(
        1,
        draft_id,
        taxonomy,
        [
            {"name": "Härtegrad", "value": "Weich"},
            {"name": "Herstellernummer", "value": "KZ-003"},
        ],
        database=database,
    )

    haerte = next(item for item in saved["missingRequiredAspects"] if item["name"] == "Härtegrad")
    assert haerte["currentValue"] == "Weich"
    assert haerte["mode"] == "SELECTION_ONLY"
    mpn = next(item for item in saved["missingRequiredAspects"] if item["name"] == "Herstellernummer")
    assert mpn["currentValue"] == "KZ-003"


def test_reject_removes_legacy_snapshot_without_description_template(tmp_path):
    import json
    import sqlite3

    database, draft_id = _database(tmp_path)
    stored = get_listing_draft(draft_id, database=database)
    assert stored is not None
    legacy = dict(stored.current_snapshot)
    del legacy["description_template"]
    payload = json.dumps(legacy)
    with sqlite3.connect(database) as conn:
        conn.execute(
            """
            UPDATE ebayListingDrafts
            SET proposedSnapshotJson = ?, currentSnapshotJson = ?
            WHERE id = ?
            """,
            (payload, payload, draft_id),
        )

    rejected = reject_shop_review_draft(1, draft_id, comment="Wrong product", database=database)
    current = get_listing_draft(draft_id, database=database)

    assert rejected == {"listingDraftId": draft_id, "status": "REJECTED"}
    assert current is not None
    assert current.status == "REJECTED"
