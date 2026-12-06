import json
import sqlite3

import pytest

from projects.seller_workspace.services.ebay.listing.schema import TAXONOMY_CACHE_SCHEMA
from projects.seller_workspace.services.ebay.listing.optimization_campaign import (
    OptimizationCampaignError,
    SourceListing,
    analysis_fingerprints,
    approve_proposals,
    begin_analysis_interaction,
    claim_analysis_batch,
    claim_application_item,
    complete_analysis_interaction,
    complete_application_item,
    create_optimization_campaign,
    get_campaign,
    list_campaign_proposals,
    list_analysis_interactions,
    plan_optimization_campaign,
    prune_analysis_interactions,
    reject_proposals,
    submit_analysis_batch,
    synchronize_source_listings,
)


def _listing(ebay_id: str, category: str, *, title: str | None = None) -> SourceListing:
    return SourceListing(
        ebay_id=ebay_id,
        marketplace_id="EBAY_FR",
        category_id=category,
        title=title or f"Produit {ebay_id}",
        description_html="<p>Description fournisseur détaillée</p>",
        aspects={"Marque": ["VEVOR"], "Couleur": ["Noir"]},
        sku=f"SKU-{ebay_id}",
        category_name=f"Catégorie {category}",
    )


def _seed_taxonomy(database, *category_ids: str) -> None:
    with sqlite3.connect(database) as conn:
        conn.executescript(TAXONOMY_CACHE_SCHEMA)
        conn.execute(
            "INSERT INTO ebayTaxonomyTrees VALUES ('EBAY_FR','71','test-v1',100)"
        )
        for category_id in category_ids:
            conn.execute(
                """
                INSERT INTO ebayTaxonomyCategories
                    (marketplaceId,categoryId,categoryTreeVersion,parentCategoryId,name,
                     pathJson,level,leaf,confirmed,cachedAt)
                VALUES ('EBAY_FR',?,'test-v1','0',?,'[]',1,1,1,100)
                """,
                (category_id, f"Catégorie {category_id}"),
            )
            conn.execute(
                "INSERT INTO ebayTaxonomyAspectCaches VALUES ('EBAY_FR',?,'test-v1',100)",
                (category_id,),
            )


def test_source_documents_are_compressed_and_reused(tmp_path):
    database = tmp_path / "campaign.db"
    listings = [_listing("1", "100"), _listing("2", "100")]

    first = synchronize_source_listings(1, listings, synced_at=100, database=database)
    second = synchronize_source_listings(1, listings, synced_at=200, database=database)

    assert first["newDocuments"] == 2
    assert second["newDocuments"] == 0
    assert second["reusedDocuments"] == 2
    with sqlite3.connect(database) as conn:
        documents = conn.execute(
            "SELECT COUNT(*),SUM(rawBytes),SUM(compressedBytes) "
            "FROM ebayListingOptimizationDocuments"
        ).fetchone()
    assert documents[0] == 2
    assert documents[2] < documents[1]


def test_source_synchronization_removes_listings_no_longer_active(tmp_path):
    database = tmp_path / "campaign.db"
    synchronize_source_listings(
        1, [_listing("1", "100"), _listing("2", "100")], database=database
    )
    synchronize_source_listings(1, [_listing("2", "100")], database=database)

    campaign = create_optimization_campaign(1, "model", database=database)

    assert campaign["totalListings"] == 1


def _complete_as_unchanged(database, campaign_id: int, reviewed_at: int = 200) -> None:
    with sqlite3.connect(database) as conn:
        conn.execute(
            "UPDATE ebayListingOptimizationItems SET status='unchanged',reviewedAt=?,updated=? "
            "WHERE campaignId=?",
            (reviewed_at, reviewed_at, campaign_id),
        )
        conn.execute(
            "UPDATE ebayListingOptimizationBatches SET status='reviewed',reviewedAt=?,updated=? "
            "WHERE campaignId=?",
            (reviewed_at, reviewed_at, campaign_id),
        )
        conn.execute(
            "UPDATE ebayListingOptimizationCampaigns SET status='completed',completedAt=?,updated=? "
            "WHERE id=?",
            (reviewed_at, reviewed_at, campaign_id),
        )


def test_incremental_plan_prioritizes_new_and_changed_and_skips_current(tmp_path):
    database = tmp_path / "campaign.db"
    synchronize_source_listings(1, [_listing("1", "100")], synced_at=100, database=database)
    baseline = create_optimization_campaign(1, "model", now=150, database=database)
    _complete_as_unchanged(database, baseline["id"], reviewed_at=200)
    synchronize_source_listings(
        1,
        [_listing("1", "100", title="Produit 1 modifié"), _listing("2", "100")],
        synced_at=300,
        database=database,
    )

    plan = plan_optimization_campaign(1, now=400, database=database)

    assert [item["ebayId"] for item in plan["candidates"]] == ["2", "1"]
    assert plan["candidates"][0]["selectionReason"] == "NEW"
    assert plan["candidates"][0]["analysisKind"] == "COMPACT_REVIEW"
    assert plan["candidates"][1]["selectionReason"] == "CHANGED"
    assert plan["candidates"][1]["changedScopes"] == ["title"]
    assert plan["selectionStats"]["UP_TO_DATE"] == 0
    campaign = create_optimization_campaign(1, "model", now=400, database=database)
    with sqlite3.connect(database) as conn:
        ordered = conn.execute(
            "SELECT item.ebayId,item.selectionReason FROM ebayListingOptimizationItems item "
            "JOIN ebayListingOptimizationBatches batch ON batch.id=item.batchId "
            "WHERE item.campaignId=? ORDER BY batch.categoryOrdinal,batch.chunkOrdinal,item.id",
            (campaign["id"],),
        ).fetchall()
    assert ordered == [("2", "NEW"), ("1", "CHANGED")]


def test_incremental_campaign_persists_scope_and_claim_metadata(tmp_path):
    database = tmp_path / "campaign.db"
    synchronize_source_listings(1, [_listing("1", "100")], synced_at=100, database=database)
    baseline = create_optimization_campaign(1, "model", now=150, database=database)
    _complete_as_unchanged(database, baseline["id"], reviewed_at=200)
    synchronize_source_listings(
        1, [_listing("1", "100"), _listing("2", "100")],
        synced_at=300, database=database,
    )

    campaign = create_optimization_campaign(1, "model", now=400, database=database)
    _seed_taxonomy(database, "100")
    claimed = claim_analysis_batch(campaign["id"], "worker", now=500, database=database)

    assert campaign["mode"] == "incremental"
    assert campaign["totalListings"] == 1
    assert campaign["selectionStats"]["NEW"] == 1
    assert claimed["items"][0]["ebayId"] == "2"
    assert claimed["items"][0]["selectionReason"] == "NEW"
    assert claimed["items"][0]["analysisKind"] == "COMPACT_REVIEW"


def test_incremental_campaign_is_not_created_when_catalog_is_current(tmp_path):
    database = tmp_path / "campaign.db"
    synchronize_source_listings(1, [_listing("1", "100")], synced_at=100, database=database)
    baseline = create_optimization_campaign(1, "model", now=150, database=database)
    _complete_as_unchanged(database, baseline["id"], reviewed_at=200)

    with pytest.raises(OptimizationCampaignError, match="catalog is up to date"):
        create_optimization_campaign(1, "model", now=300, database=database)


def test_incremental_plan_ignores_visual_only_html_changes(tmp_path):
    database = tmp_path / "campaign.db"
    original = _listing("1", "100")
    synchronize_source_listings(1, [original], synced_at=100, database=database)
    baseline = create_optimization_campaign(1, "model", now=150, database=database)
    _complete_as_unchanged(database, baseline["id"], reviewed_at=200)
    reformatted = SourceListing(
        **{**original.__dict__, "description_html": "<div> Description fournisseur détaillée </div>"}
    )
    synchronize_source_listings(1, [reformatted], synced_at=300, database=database)

    plan = plan_optimization_campaign(1, now=400, database=database)

    assert plan["candidateCount"] == 0
    assert plan["selectionStats"]["UP_TO_DATE"] == 1


def test_incremental_plan_uses_applied_changes_as_the_next_baseline(tmp_path):
    database = tmp_path / "campaign.db"
    original = _listing("1", "100", title="Ancien titre produit")
    synchronize_source_listings(1, [original], synced_at=100, database=database)
    campaign = create_optimization_campaign(1, "model", now=150, database=database)
    optimized_title = "Nouveau titre produit optimisé et suffisamment descriptif pour eBay"
    with sqlite3.connect(database) as conn:
        conn.execute(
            "UPDATE ebayListingOptimizationItems SET status='applied',proposalJson=?,"
            "reviewedAt=180,appliedAt=200,updated=200 WHERE campaignId=?",
            (json.dumps({"title": optimized_title}), campaign["id"]),
        )
        conn.execute(
            "UPDATE ebayListingOptimizationCampaigns SET status='completed',completedAt=200,"
            "updated=200 WHERE id=?",
            (campaign["id"],),
        )
    synchronize_source_listings(
        1, [_listing("1", "100", title=optimized_title)], synced_at=300, database=database,
    )

    plan = plan_optimization_campaign(1, now=400, database=database)

    assert plan["candidateCount"] == 0
    assert plan["selectionStats"]["UP_TO_DATE"] == 1


def test_incremental_plan_selects_stale_and_full_is_explicit(tmp_path):
    database = tmp_path / "campaign.db"
    synchronize_source_listings(1, [_listing("1", "100")], synced_at=100, database=database)
    baseline = create_optimization_campaign(1, "model", now=150, database=database)
    _complete_as_unchanged(database, baseline["id"], reviewed_at=200)

    stale = plan_optimization_campaign(
        1, now=200 + 184 * 86400, stale_after_days=183, database=database,
    )
    full = plan_optimization_campaign(1, mode="full", now=400, database=database)

    assert stale["candidates"][0]["selectionReason"] == "STALE"
    assert full["candidates"][0]["selectionReason"] == "FULL"


def test_incremental_plan_spreads_stale_reviews_with_a_limit(tmp_path):
    database = tmp_path / "campaign.db"
    synchronize_source_listings(
        1, [_listing(str(index), "100") for index in range(3)],
        synced_at=100, database=database,
    )
    baseline = create_optimization_campaign(1, "model", now=150, database=database)
    _complete_as_unchanged(database, baseline["id"], reviewed_at=200)

    plan = plan_optimization_campaign(
        1, now=200 + 184 * 86400, stale_after_days=183, stale_limit=2,
        database=database,
    )

    assert plan["candidateCount"] == 2
    assert plan["selectionStats"]["STALE"] == 2
    assert plan["selectionStats"]["STALE_DEFERRED"] == 1


def test_failed_item_waits_for_a_new_prompt_version_before_retry(tmp_path):
    database = tmp_path / "campaign.db"
    synchronize_source_listings(1, [_listing("1", "100")], synced_at=100, database=database)
    campaign = create_optimization_campaign(
        1, "model", prompt_version="prompt-v1", now=150, database=database,
    )
    with sqlite3.connect(database) as conn:
        conn.execute(
            "UPDATE ebayListingOptimizationItems SET status='failed',promptVersion='prompt-v1',"
            "validationJson=?,reviewedAt=200,updated=200 WHERE campaignId=?",
            (json.dumps({"valid": False}), campaign["id"]),
        )
        conn.execute(
            "UPDATE ebayListingOptimizationCampaigns SET status='completed',completedAt=200,"
            "updated=200 WHERE id=?",
            (campaign["id"],),
        )

    blocked = plan_optimization_campaign(
        1, prompt_version="prompt-v1", now=300, database=database,
    )
    retryable = plan_optimization_campaign(
        1, prompt_version="prompt-v2", now=300, database=database,
    )

    assert blocked["candidateCount"] == 0
    assert blocked["blockedCount"] == 1
    assert retryable["candidates"][0]["selectionReason"] == "RETRYABLE"


def test_analysis_fingerprints_ignore_aspect_order_but_detect_evidence_change():
    first = _listing("1", "100").payload()
    second = dict(first)
    second["aspects"] = {"Couleur": ["Noir"], "Marque": ["VEVOR"]}
    assert analysis_fingerprints(first) == analysis_fingerprints(second)

    second["descriptionHtml"] = "<p>Nouvelle preuve technique</p>"
    assert analysis_fingerprints(first)["evidence"] != analysis_fingerprints(second)["evidence"]


def test_campaign_groups_ten_categories_and_splits_large_category(tmp_path):
    database = tmp_path / "campaign.db"
    listings = []
    for category in range(1, 12):
        count = 3 if category == 1 else 1
        listings.extend(_listing(f"{category}-{index}", str(category)) for index in range(count))
    synchronize_source_listings(1, listings, synced_at=100, database=database)

    campaign = create_optimization_campaign(
        1, "gpt-test", category_batch_size=10, listing_batch_size=2,
        now=200, database=database,
    )

    assert campaign["totalCategories"] == 11
    assert campaign["totalListings"] == 13
    assert campaign["totalMacroLots"] == 2
    assert campaign["totalPromptBatches"] == 12
    assert campaign["progressPercent"] == 0


def test_claim_resume_and_model_attribution(tmp_path):
    database = tmp_path / "campaign.db"
    synchronize_source_listings(
        1, [_listing("1", "100"), _listing("2", "100")],
        synced_at=100, database=database,
    )
    campaign = create_optimization_campaign(
        1, "ChatGPT Free (model non exposé)", listing_batch_size=2,
        now=200, database=database,
    )
    _seed_taxonomy(database, "100")

    first = claim_analysis_batch(campaign["id"], "extension-a", now=300, database=database)
    assert first is not None
    assert len(first["items"]) == 2
    assert claim_analysis_batch(campaign["id"], "extension-b", now=301, database=database) is None
    resumed = claim_analysis_batch(campaign["id"], "extension-b", now=1201, database=database)
    assert resumed is not None
    assert resumed["batchId"] == first["batchId"]
    proposals = [
        {"ebayId": item["ebayId"], "changes": {}, "validation": {"valid": True}}
        for item in resumed["items"]
    ]
    result = submit_analysis_batch(
        campaign["id"], resumed["batchId"], resumed["leaseOwner"], proposals,
        model_name="gpt-5.2", reviewed_at=1300, database=database,
    )

    assert result["status"] == "review"
    assert result["progressPercent"] == 100
    assert result["itemCounts"] == {"unchanged": 2}
    with sqlite3.connect(database) as conn:
        rows = conn.execute(
            "SELECT DISTINCT modelName,reviewedAt FROM ebayListingOptimizationItems"
        ).fetchall()
    assert rows == [("gpt-5.2", 1300)]


def test_submission_must_cover_claimed_batch(tmp_path):
    database = tmp_path / "campaign.db"
    synchronize_source_listings(
        1, [_listing("1", "100"), _listing("2", "100")],
        synced_at=100, database=database,
    )
    campaign = create_optimization_campaign(1, "model", database=database)
    _seed_taxonomy(database, "100")
    claimed = claim_analysis_batch(campaign["id"], "worker", database=database)

    with pytest.raises(OptimizationCampaignError, match="cover every listing"):
        submit_analysis_batch(
            campaign["id"], claimed["batchId"], claimed["leaseOwner"],
            [{"ebayId": "1", "changes": {}}], database=database,
        )


def test_submission_rejects_description_or_any_out_of_scope_field(tmp_path):
    database = tmp_path / "campaign.db"
    synchronize_source_listings(1, [_listing("1", "100")], database=database)
    campaign = create_optimization_campaign(1, "model", database=database)
    _seed_taxonomy(database, "100")
    claimed = claim_analysis_batch(campaign["id"], "worker", database=database)

    with pytest.raises(OptimizationCampaignError, match="forbidden fields: description"):
        submit_analysis_batch(
            campaign["id"], claimed["batchId"], claimed["leaseOwner"],
            [{"ebayId": "1", "changes": {"description": "Interdit"}}],
            database=database,
        )


def test_submission_ignores_only_an_empty_redundant_nested_changes_object(tmp_path):
    database = tmp_path / "campaign.db"
    synchronize_source_listings(1, [_listing("1", "100")], database=database)
    campaign = create_optimization_campaign(1, "model", database=database)
    _seed_taxonomy(database, "100")
    claimed = claim_analysis_batch(campaign["id"], "worker", database=database)

    result = submit_analysis_batch(
        campaign["id"], claimed["batchId"], claimed["leaseOwner"],
        [{"ebayId": "1", "changes": {"changes": {}}}],
        database=database,
    )

    assert result["status"] == "review"
    assert result["itemCounts"] == {"unchanged": 1}
    with sqlite3.connect(database) as conn:
        stored = conn.execute(
            "SELECT proposalJson FROM ebayListingOptimizationItems WHERE ebayId='1'"
        ).fetchone()[0]
    assert json.loads(stored) == {}


def test_submission_rejects_nonempty_nested_changes_object(tmp_path):
    database = tmp_path / "campaign.db"
    synchronize_source_listings(1, [_listing("1", "100")], database=database)
    campaign = create_optimization_campaign(1, "model", database=database)
    _seed_taxonomy(database, "100")
    claimed = claim_analysis_batch(campaign["id"], "worker", database=database)

    with pytest.raises(OptimizationCampaignError, match="forbidden fields: changes"):
        submit_analysis_batch(
            campaign["id"], claimed["batchId"], claimed["leaseOwner"],
            [{"ebayId": "1", "changes": {"changes": {"title": "unsafe"}}}],
            database=database,
        )


def test_only_one_active_campaign_per_shop(tmp_path):
    database = tmp_path / "campaign.db"
    synchronize_source_listings(1, [_listing("1", "100")], database=database)
    first = create_optimization_campaign(1, "model", database=database)

    with pytest.raises(OptimizationCampaignError, match=f"campaign {first['id']} is still active"):
        create_optimization_campaign(1, "model", database=database)

    assert get_campaign(first["id"], database=database)["id"] == first["id"]


def test_approved_change_is_claimed_then_completed_separately(tmp_path):
    database = tmp_path / "campaign.db"
    synchronize_source_listings(1, [_listing("1", "100")], synced_at=100, database=database)
    campaign = create_optimization_campaign(1, "model-a", now=200, database=database)
    _seed_taxonomy(database, "100")
    batch = claim_analysis_batch(campaign["id"], "analysis", now=300, database=database)
    submit_analysis_batch(
        campaign["id"], batch["batchId"], batch["leaseOwner"],
        [{
            "ebayId": "1",
            "changes": {"title": "VEVOR Produit professionnel complet robuste pour atelier usage quotidien"},
            "validation": {"blockingErrors": []},
        }],
        reviewed_at=400, database=database,
    )
    approve_proposals(campaign["id"], ["1"], approved_at=500, database=database)

    item = claim_application_item(campaign["id"], "publisher", now=600, database=database)

    assert item["ebayId"] == "1"
    assert "title" in item["changes"]
    result = complete_application_item(
        item["itemId"], item["leaseOwner"], now=700, database=database,
    )
    assert result["status"] == "completed"
    assert result["itemCounts"] == {"applied": 1}


def test_application_fails_closed_when_ebay_source_changed(tmp_path):
    database = tmp_path / "campaign.db"
    synchronize_source_listings(1, [_listing("1", "100")], synced_at=100, database=database)
    campaign = create_optimization_campaign(1, "model-a", now=200, database=database)
    _seed_taxonomy(database, "100")
    batch = claim_analysis_batch(campaign["id"], "analysis", now=300, database=database)
    submit_analysis_batch(
        campaign["id"], batch["batchId"], batch["leaseOwner"],
        [{"ebayId": "1", "changes": {
            "title": "VEVOR Produit professionnel complet robuste pour atelier usage quotidien"
        }, "validation": {}}],
        reviewed_at=400, database=database,
    )
    approve_proposals(campaign["id"], ["1"], approved_at=500, database=database)
    synchronize_source_listings(
        1, [_listing("1", "100", title="Titre modifié directement sur eBay")],
        synced_at=550, database=database,
    )

    assert claim_application_item(campaign["id"], "publisher", now=600, database=database) is None
    with sqlite3.connect(database) as conn:
        status, error = conn.execute(
            "SELECT status,lastError FROM ebayListingOptimizationItems WHERE ebayId='1'"
        ).fetchone()
    assert status == "failed"
    assert error.startswith("source_drift")


def test_review_rows_can_be_listed_and_rejected(tmp_path):
    database = tmp_path / "campaign.db"
    synchronize_source_listings(1, [_listing("1", "100")], database=database)
    campaign = create_optimization_campaign(1, "model-a", database=database)
    _seed_taxonomy(database, "100")
    batch = claim_analysis_batch(campaign["id"], "analysis", database=database)
    submit_analysis_batch(
        campaign["id"], batch["batchId"], batch["leaseOwner"],
        [{"ebayId": "1", "changes": {
            "title": "VEVOR Produit professionnel complet robuste pour atelier usage quotidien"
        }}],
        database=database,
    )

    review = list_campaign_proposals(
        campaign["id"], status="proposed", database=database
    )
    assert review["total"] == 1
    assert review["items"][0]["source"]["title"] == "Produit 1"
    assert review["items"][0]["changes"]["title"].startswith("VEVOR")

    result = reject_proposals(campaign["id"], ["1"], database=database)
    assert result["itemCounts"] == {"rejected": 1}


def test_exact_chatgpt_interaction_is_compressed_and_reviewable(tmp_path):
    database = tmp_path / "campaign.db"
    synchronize_source_listings(1, [_listing("1", "100")], database=database)
    campaign = create_optimization_campaign(1, "ChatGPT Free", database=database)
    _seed_taxonomy(database, "100")
    batch = claim_analysis_batch(campaign["id"], "extension-a", database=database)
    prompt = "Analyse exacte " + ("produit atelier " * 100)
    interaction_id = begin_analysis_interaction(
        campaign["id"], batch["batchId"], batch["leaseOwner"], "extension-a",
        "category_title", prompt, started_at_ms=1_000_000, database=database,
    )
    complete_analysis_interaction(
        campaign["id"], interaction_id,
        effective_prompt=prompt + "\nJSON SAFETY",
        response_raw='{"items":[]}', response_json={"items": []},
        invalid_attempts=[{
            "attemptNo": 1, "raw": "réponse sans JSON", "error": "JSON invalide",
            "repairPrompt": "Réponds uniquement en JSON",
        }],
        completed_at_ms=1_002_500, database=database,
    )

    audit = list_analysis_interactions(campaign["id"], database=database)

    assert audit["total"] == 1
    assert audit["items"][0]["prompt"] == prompt + "\nJSON SAFETY"
    assert audit["items"][0]["response"]["raw"] == '{"items":[]}'
    assert audit["items"][0]["response"]["invalidAttempts"][0]["raw"] == "réponse sans JSON"
    assert audit["items"][0]["durationMs"] == 2500
    assert audit["items"][0]["retryCount"] == 1
    with sqlite3.connect(database) as conn:
        raw_size, compressed_size = conn.execute(
            "SELECT rawBytes,compressedBytes FROM ebayListingOptimizationAuditDocuments "
            "WHERE contentType='prompt'"
        ).fetchone()
    assert compressed_size < raw_size


def test_chatgpt_audit_retention_removes_old_interactions_and_documents(tmp_path):
    database = tmp_path / "campaign.db"
    synchronize_source_listings(1, [_listing("1", "100")], database=database)
    campaign = create_optimization_campaign(1, "model", now=100, database=database)
    _seed_taxonomy(database, "100")
    batch = claim_analysis_batch(campaign["id"], "worker", now=200, database=database)
    interaction_id = begin_analysis_interaction(
        campaign["id"], batch["batchId"], batch["leaseOwner"], "worker",
        "aspects", "prompt ancien", started_at_ms=200_000, database=database,
    )
    complete_analysis_interaction(
        campaign["id"], interaction_id, response_raw="{}", response_json={},
        completed_at_ms=201_000, database=database,
    )

    result = prune_analysis_interactions(
        retention_days=183, now=200 + 184 * 86400, database=database
    )

    assert result["deletedInteractions"] == 1
    assert result["deletedDocuments"] == 2
