import json

from projects.seller_workspace.scripts.maintenance import manage_ebay_listing_draft as CLI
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
    list_draft_review_events,
)
from projects.seller_workspace.services.ebay.listing.schema import (
    DRAFT_REVIEW_SCHEMA,
    LISTING_PIPELINE_AUDIT_SCHEMA,
    SOURCE_CAPTURE_SCHEMA,
    apply_listing_schema_change,
)
from projects.seller_workspace.tests.sqlite_test_support import ensure_core_parent_tables


class Taxonomy:
    def confirm_category_leaf(self, marketplace_id, category_id):
        assert marketplace_id == "EBAY_FR"
        assert category_id == "15280"
        return CategoryCandidate("15280", "Tapis de course", ("Sports", "Tapis de course"), True)

    def get_or_refresh_category_aspects(self, marketplace_id, category_id):
        assert marketplace_id == "EBAY_FR"
        assert category_id == "15280"
        return (AspectDefinition("Numéro de pièce fabricant", True, "FREE_TEXT", "SINGLE", ()),)


def setup_draft(tmp_path):
    database = tmp_path / "database.db"
    ensure_core_parent_tables(database, shop_ids=(1,))
    apply_listing_schema_change(
        "review-cli",
        SOURCE_CAPTURE_SCHEMA + DRAFT_REVIEW_SCHEMA + LISTING_PIPELINE_AUDIT_SCHEMA,
        database=database,
        backup_dir=tmp_path / "backups",
    )
    product = CanonicalProduct(
        "amazon",
        "B0TEST",
        "https://www.amazon.co.uk/dp/B0TEST",
        "ACME treadmill",
        "Treadmill",
        {"brand": "ACME"},
        ("https://images.example/main.jpg",),
    )
    source = create_product_source({"html_sha256": "a" * 64}, product, database=database)
    prepared = PreparedListingDraft(
        "EBAY_FR",
        "B0TEST",
        CategoryResolution("15280", "Treadmill", "treadmill"),
        ListingProposal(
            "ACME treadmill",
            "Treadmill",
            (AspectProposal("Numéro de pièce fabricant", None, None),),
            ("https://images.example/main.jpg",),
            "https://images.example/main.jpg",
        ),
    )
    stored = create_listing_draft(1, prepared, database=database)
    link_listing_draft_source(stored.draft_id, source.product_draft_id, database=database)
    return database, stored.draft_id


def test_accept_blocks_unknown_required_aspect(tmp_path, monkeypatch, capsys):
    database, draft_id = setup_draft(tmp_path)
    monkeypatch.setattr(CLI, "create_taxonomy", lambda database: Taxonomy())

    result = CLI.main(["--database", str(database), "accept", "--draft-id", str(draft_id), "--reviewer", "Alice"])

    assert result == 2
    assert "required_aspect_missing" in capsys.readouterr().err
    assert get_listing_draft(draft_id, database=database).status == "NEEDS_REVIEW"


def test_correct_validates_and_records_human_evidence(tmp_path, monkeypatch):
    database, draft_id = setup_draft(tmp_path)
    monkeypatch.setattr(CLI, "create_taxonomy", lambda database: Taxonomy())
    exported = tmp_path / "review.json"
    assert (
        CLI.main(
            [
                "--database",
                str(database),
                "export",
                "--draft-id",
                str(draft_id),
                "--output-json",
                str(exported),
            ]
        )
        == 0
    )
    payload = json.loads(exported.read_text(encoding="utf-8"))
    payload["proposal"]["aspects"][0] = {
        "name": "Numéro de pièce fabricant",
        "value": "X390",
        "evidence": "Verified on the physical product label",
    }
    exported.write_text(json.dumps(payload), encoding="utf-8")

    result = CLI.main(
        [
            "--database",
            str(database),
            "correct",
            "--draft-id",
            str(draft_id),
            "--reviewer",
            "Alice",
            "--comment",
            "MPN checked on the product label",
            "--input-json",
            str(exported),
        ]
    )

    assert result == 0
    stored = get_listing_draft(draft_id, database=database)
    assert stored.status == "VALIDATED_DRAFT"
    assert stored.current_snapshot["proposal"]["aspects"][0]["value"] == "X390"
    event = list_draft_review_events(draft_id, database=database)[0]
    assert event.decision == "CORRECT"
    assert event.resulting_status == "VALIDATED_DRAFT"
    assert event.reviewer == "Alice"
