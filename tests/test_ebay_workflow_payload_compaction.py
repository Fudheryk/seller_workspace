from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest

from projects.seller_workspace.services.ebay.listing import assisted_publication_service
from projects.seller_workspace.services.ebay.listing.capture_quality import (
    refresh_capture_would_degrade,
)
from projects.seller_workspace.services.ebay.listing.repository import (
    canonical_product_from_stored,
    get_latest_validated_llm_run,
    get_listing_draft,
    get_product_source,
    list_draft_review_events,
    reopen_validated_listing_draft,
)
from projects.seller_workspace.services.ebay.listing.workflow_payload_compaction import (
    REJECTED_LLM_RETENTION_SECONDS,
    compact_completed_title_only_payloads,
    compact_proof_json,
    compact_workflow_payloads,
    dry_run_workflow_payload_compaction,
    is_compacted_payload,
    safely_completed_listing_draft_ids,
    workflow_payload_compaction_enabled,
)


NOW = 1_800_000_000


def _encode(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def test_production_compaction_is_opt_in(monkeypatch):
    monkeypatch.delenv("EBAY_WORKFLOW_PAYLOAD_COMPACTION_ENABLED", raising=False)
    assert workflow_payload_compaction_enabled() is False
    monkeypatch.setenv("EBAY_WORKFLOW_PAYLOAD_COMPACTION_ENABLED", "1")
    assert workflow_payload_compaction_enabled() is True


def _database(tmp_path: Path) -> Path:
    database = tmp_path / "workflow-compaction.db"
    with sqlite3.connect(database) as conn:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.executescript(
            """
            CREATE TABLE shops (id INTEGER PRIMARY KEY);
            CREATE TABLE ebayAccounts (id INTEGER PRIMARY KEY);
            CREATE TABLE quantities (id INTEGER PRIMARY KEY, label TEXT NOT NULL);
            CREATE TABLE products (id INTEGER PRIMARY KEY);
            CREATE TABLE ebaySourceCaptures (
                id INTEGER PRIMARY KEY, sourceType TEXT NOT NULL, sourceId TEXT NOT NULL,
                sourceUrl TEXT, rawPayloadJson TEXT NOT NULL, capturedAt INTEGER NOT NULL
            );
            CREATE TABLE ebayProductDrafts (
                id INTEGER PRIMARY KEY, sourceCaptureId INTEGER NOT NULL,
                canonicalPayloadJson TEXT NOT NULL, status TEXT NOT NULL,
                created INTEGER NOT NULL, updated INTEGER NOT NULL,
                FOREIGN KEY(sourceCaptureId) REFERENCES ebaySourceCaptures(id)
            );
            CREATE TABLE ebayListingDrafts (
                id INTEGER PRIMARY KEY, shopId INTEGER NOT NULL, marketplaceId TEXT NOT NULL,
                sourceId TEXT NOT NULL, targetEbayId TEXT, proposedSnapshotJson TEXT NOT NULL,
                currentSnapshotJson TEXT NOT NULL, status TEXT NOT NULL,
                reviewCount INTEGER NOT NULL, created INTEGER NOT NULL, updated INTEGER NOT NULL,
                FOREIGN KEY(shopId) REFERENCES shops(id)
            );
            CREATE TABLE ebayListingDraftSources (
                listingDraftId INTEGER PRIMARY KEY, productDraftId INTEGER NOT NULL UNIQUE,
                created INTEGER NOT NULL,
                FOREIGN KEY(listingDraftId) REFERENCES ebayListingDrafts(id),
                FOREIGN KEY(productDraftId) REFERENCES ebayProductDrafts(id)
            );
            CREATE TABLE ebayDraftReviewEvents (
                id INTEGER PRIMARY KEY, listingDraftId INTEGER NOT NULL, sequence INTEGER NOT NULL,
                reviewer TEXT NOT NULL, decision TEXT NOT NULL, resultingStatus TEXT NOT NULL,
                proposedSnapshotJson TEXT NOT NULL, finalSnapshotJson TEXT,
                correctionsJson TEXT NOT NULL, comment TEXT, created INTEGER NOT NULL,
                FOREIGN KEY(listingDraftId) REFERENCES ebayListingDrafts(id)
            );
            CREATE TABLE ebayLlmRuns (
                id INTEGER PRIMARY KEY, productDraftId INTEGER NOT NULL, listingDraftId INTEGER,
                step TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL, mode TEXT NOT NULL,
                requestHash TEXT NOT NULL, responseJson TEXT NOT NULL, responseId TEXT,
                inputTokens INTEGER, outputTokens INTEGER, status TEXT NOT NULL, created INTEGER NOT NULL,
                FOREIGN KEY(productDraftId) REFERENCES ebayProductDrafts(id),
                FOREIGN KEY(listingDraftId) REFERENCES ebayListingDrafts(id)
            );
            CREATE TABLE ebayPendingReviewOffers (
                listingDraftId INTEGER PRIMARY KEY, ebayAccountId INTEGER NOT NULL,
                marketplaceId TEXT NOT NULL, sku TEXT NOT NULL, offerId TEXT, listingId TEXT,
                status TEXT NOT NULL, inventoryPayloadJson TEXT NOT NULL,
                offerPayloadJson TEXT NOT NULL, inventoryPayloadHash TEXT NOT NULL,
                offerPayloadHash TEXT NOT NULL, liveQuantity INTEGER, lastError TEXT,
                created INTEGER NOT NULL, updated INTEGER NOT NULL, publishedAt INTEGER,
                activatedAt INTEGER, rejectedAt INTEGER,
                FOREIGN KEY(listingDraftId) REFERENCES ebayListingDrafts(id),
                FOREIGN KEY(ebayAccountId) REFERENCES ebayAccounts(id)
            );
            CREATE TABLE ebayPendingOfferEvents (
                id INTEGER PRIMARY KEY AUTOINCREMENT, listingDraftId INTEGER NOT NULL,
                eventType TEXT NOT NULL, fromStatus TEXT, toStatus TEXT NOT NULL,
                detailsJson TEXT NOT NULL DEFAULT '{}', created INTEGER NOT NULL DEFAULT 0,
                FOREIGN KEY(listingDraftId) REFERENCES ebayPendingReviewOffers(listingDraftId)
            );
            CREATE TABLE ebayAssistedPublicationWorkflows (
                listingDraftId INTEGER PRIMARY KEY, status TEXT NOT NULL, feeEstimateJson TEXT,
                offerId TEXT, listingId TEXT, productId INTEGER, lastError TEXT,
                created INTEGER NOT NULL, updated INTEGER NOT NULL,
                FOREIGN KEY(listingDraftId) REFERENCES ebayListingDrafts(id)
            );
            CREATE TABLE listings (
                shopId INTEGER NOT NULL, productId INTEGER NOT NULL, ebayId INTEGER NOT NULL,
                quantityId INTEGER, PRIMARY KEY(shopId, ebayId),
                FOREIGN KEY(shopId) REFERENCES shops(id),
                FOREIGN KEY(productId) REFERENCES products(id),
                FOREIGN KEY(quantityId) REFERENCES quantities(id)
            );
            CREATE TABLE ebayConfirmedListingAssociations (
                shopId INTEGER NOT NULL, ebayId TEXT NOT NULL, productId INTEGER NOT NULL,
                source TEXT NOT NULL, PRIMARY KEY(shopId, ebayId)
            );
            CREATE TABLE ebayListingRoutes (
                shopId INTEGER NOT NULL, ebayId TEXT NOT NULL, ebayAccountId INTEGER,
                marketplaceId TEXT NOT NULL, apiModel TEXT NOT NULL, offerId TEXT, sku TEXT,
                PRIMARY KEY(shopId, ebayId)
            );
            """
        )
        conn.executemany("INSERT INTO shops(id) VALUES (?)", [(1,)])
        conn.execute("INSERT INTO ebayAccounts(id) VALUES (1)")
        conn.execute("INSERT INTO quantities(id,label) VALUES (1,'Suiveur')")
        conn.executemany("INSERT INTO products(id) VALUES (?)", [(100,), (200,), (300,), (400,)])
        for draft_id, workflow_status, pending_status, product_id in (
            (1, "COMPLETED", "PUBLISHED_LIVE", 100),
            (2, "AWAITING_CONFIRMATION", "OFFER_CREATED", 200),
            (3, "FAILED", "PUBLISHING", 300),
            (4, "COMPLETED", "PUBLISHED_LIVE", 400),
        ):
            _insert_workflow(conn, draft_id, workflow_status, pending_status, product_id)
        # Draft 1 has every cross-table guard. Draft 4 intentionally lacks its route.
        for draft_id, product_id in ((1, 100), (4, 400)):
            listing_id = str(9000 + draft_id)
            conn.execute(
                "INSERT INTO listings(shopId,productId,ebayId,quantityId) VALUES (1,?,?,1)",
                (product_id, int(listing_id)),
            )
            conn.execute(
                "INSERT INTO ebayConfirmedListingAssociations VALUES (1,?,?, 'publication')",
                (listing_id, product_id),
            )
        conn.execute(
            "INSERT INTO ebayListingRoutes VALUES (1,'9001',1,'EBAY_GB','inventory','offer-1','sku-1')"
        )
        # Old/new rejected results are deliberately unrelated to a completed workflow.
        conn.execute(
            """INSERT INTO ebayLlmRuns VALUES
               (90,11,NULL,'FIELDS','manual','browser','mock',? ,? ,NULL,NULL,NULL,'REJECTED',?),
               (91,11,NULL,'FIELDS','manual','browser','mock',? ,? ,NULL,NULL,NULL,'REJECTED',?)""",
            (
                "9" * 64,
                _encode({"error": "old", "payload": "x" * 2000}),
                NOW - REJECTED_LLM_RETENTION_SECONDS - 1,
                "8" * 64,
                _encode({"error": "new", "payload": "x" * 2000}),
                NOW - REJECTED_LLM_RETENTION_SECONDS + 1,
            ),
        )
    return database


def _insert_workflow(conn, draft_id: int, workflow_status: str, pending_status: str, product_id: int) -> None:
    capture_id = draft_id
    product_draft_id = draft_id * 10 + 1
    listing_id = str(9000 + draft_id)
    raw = {
        "title": f"Source {draft_id}",
        "description": "raw description " * 400,
        "facts": {"power": "100 W"},
        "images": [f"https://example.test/{draft_id}.jpg"],
        "videos": [f"https://example.test/{draft_id}.mp4"],
        "supplier_layout": {"blocks": [{"text": "large" * 100}], "specs": []},
        "source_price": "12.34",
        "source_currency": "GBP",
        "availability": "IN_STOCK",
        "http_status": 200,
        "html_sha256": "a" * 64,
        "html_bytes": 12345,
        "cleaned_html_sha256": "b" * 64,
        "cleaned_html_bytes": 10000,
        "removed_elements": 2,
        "removed_attributes": 4,
    }
    canonical = {
        "source_type": "vevor",
        "source_id": f"source-{draft_id}",
        "source_url": f"https://www.vevor.co.uk/p_{draft_id}",
        "title": f"Canonical {draft_id}",
        "description": "canonical description " * 300,
        "facts": {"power": "100 W"},
        "images": [f"https://example.test/{draft_id}.jpg"],
        "videos": [f"https://example.test/{draft_id}.mp4"],
    }
    snapshot = {
        "marketplace_id": "EBAY_GB",
        "source_id": f"source-{draft_id}",
        "status": "NEEDS_REVIEW",
        "category": {
            "selected_category_id": "123",
            "reason": "test",
            "evidence": "test",
        },
        "proposal": {
            "title": f"Listing {draft_id}",
            "description": "listing description " * 300,
            "aspects": [],
            "images": [f"https://example.test/{draft_id}.jpg"],
            "primary_image": f"https://example.test/{draft_id}.jpg",
        },
        "description_template": "none",
    }
    inventory = _encode({"product": snapshot["proposal"], "availability": {"quantity": 1}})
    offer = _encode({"listingDescription": snapshot["proposal"]["description"], "availableQuantity": 1})
    conn.execute(
        "INSERT INTO ebaySourceCaptures VALUES (?,?,?,?,?,?)",
        (capture_id, "vevor", f"source-{draft_id}", canonical["source_url"], _encode(raw), NOW),
    )
    conn.execute(
        "INSERT INTO ebayProductDrafts VALUES (?,?,?,'CANONICALIZED',?,?)",
        (product_draft_id, capture_id, _encode(canonical), NOW, NOW),
    )
    conn.execute(
        "INSERT INTO ebayListingDrafts VALUES (?,?,?,?,NULL,?,?,'VALIDATED_DRAFT',1,?,?)",
        (draft_id, 1, "EBAY_GB", f"source-{draft_id}", _encode(snapshot), _encode(snapshot), NOW, NOW),
    )
    conn.execute(
        "INSERT INTO ebayListingDraftSources VALUES (?,?,?)",
        (draft_id, product_draft_id, NOW),
    )
    conn.execute(
        "INSERT INTO ebayDraftReviewEvents VALUES (?,?,1,'operator','ACCEPT','VALIDATED_DRAFT',?,?,'[]','ok',?)",
        (draft_id, draft_id, _encode(snapshot), _encode(snapshot), NOW),
    )
    conn.execute(
        "INSERT INTO ebayLlmRuns VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            draft_id * 10,
            product_draft_id,
            None,
            "CATEGORY",
            "manual",
            "browser",
            "mock",
            str(draft_id) * 64,
            _encode({"selected_category_id": "123", "reason": "x", "evidence": "x"}),
            None,
            None,
            None,
            "VALIDATED",
            NOW,
        ),
    )
    conn.execute(
        "INSERT INTO ebayLlmRuns VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            draft_id * 10 + 1,
            product_draft_id,
            draft_id,
            "FIELDS",
            "manual",
            "browser",
            "mock",
            "f" * 64,
            _encode(snapshot["proposal"]),
            None,
            None,
            None,
            "VALIDATED",
            NOW,
        ),
    )
    conn.execute(
        """INSERT INTO ebayPendingReviewOffers VALUES
           (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            draft_id,
            1,
            "EBAY_GB",
            f"sku-{draft_id}",
            f"offer-{draft_id}",
            listing_id,
            pending_status,
            inventory,
            offer,
            hashlib.sha256(inventory.encode()).hexdigest(),
            hashlib.sha256(offer.encode()).hexdigest(),
            1 if pending_status == "PUBLISHED_LIVE" else None,
            None,
            NOW,
            NOW,
            NOW if pending_status == "PUBLISHED_LIVE" else None,
            None,
            None,
        ),
    )
    conn.execute(
        "INSERT INTO ebayAssistedPublicationWorkflows VALUES (?,?,?,?,?,?,?,?,?)",
        (
            draft_id,
            workflow_status,
            _encode(
                {
                    "source": "eBay Inventory API getListingFees",
                    "publicationMode": "immediate",
                    "publicationQuantity": 1,
                }
            ),
            f"offer-{draft_id}",
            listing_id,
            product_id,
            None,
            NOW,
            NOW,
        ),
    )


def _payloads(database: Path, draft_id: int) -> dict[str, str]:
    with sqlite3.connect(database) as conn:
        pending = conn.execute(
            "SELECT inventoryPayloadJson,offerPayloadJson FROM ebayPendingReviewOffers WHERE listingDraftId=?",
            (draft_id,),
        ).fetchone()
        draft = conn.execute(
            "SELECT proposedSnapshotJson,currentSnapshotJson FROM ebayListingDrafts WHERE id=?",
            (draft_id,),
        ).fetchone()
        capture = conn.execute(
            """SELECT c.rawPayloadJson,p.canonicalPayloadJson FROM ebayListingDraftSources l
               JOIN ebayProductDrafts p ON p.id=l.productDraftId
               JOIN ebaySourceCaptures c ON c.id=p.sourceCaptureId WHERE l.listingDraftId=?""",
            (draft_id,),
        ).fetchone()
    return {
        "inventory": pending[0],
        "offer": pending[1],
        "proposed": draft[0],
        "current": draft[1],
        "raw": capture[0],
        "canonical": capture[1],
    }


def test_only_cross_table_safe_completed_workflow_is_compacted(tmp_path):
    database = _database(tmp_path)
    before = {draft_id: _payloads(database, draft_id) for draft_id in (1, 2, 3, 4)}

    with sqlite3.connect(database) as conn:
        assert safely_completed_listing_draft_ids(conn) == (1,)
    stats = compact_workflow_payloads(database=database, now=NOW)

    assert sum(item.bytes_saved for item in stats) > 0
    for draft_id in (2, 3, 4):
        assert _payloads(database, draft_id) == before[draft_id]
    after = _payloads(database, 1)
    assert is_compacted_payload(after["inventory"])
    assert is_compacted_payload(after["offer"])
    assert is_compacted_payload(after["proposed"])
    assert is_compacted_payload(after["raw"])
    assert after["current"] == before[1]["current"]
    assert after["canonical"] == before[1]["canonical"]
    raw = json.loads(after["raw"])
    assert raw["source_price"] == "12.34"
    assert raw["source_currency"] == "GBP"
    assert raw["availability"] == "IN_STOCK"
    assert "title" not in raw and "description" not in raw and "images" not in raw
    with sqlite3.connect(database) as conn:
        review = conn.execute(
            "SELECT proposedSnapshotJson,finalSnapshotJson,correctionsJson FROM ebayDraftReviewEvents WHERE listingDraftId=1"
        ).fetchone()
        category, fields = conn.execute(
            "SELECT responseJson FROM ebayLlmRuns WHERE listingDraftId IS NULL AND productDraftId=11"
        ).fetchone(), conn.execute(
            "SELECT responseJson FROM ebayLlmRuns WHERE listingDraftId=1 AND step='FIELDS'"
        ).fetchone()
        rejected = dict(conn.execute("SELECT id,responseJson FROM ebayLlmRuns WHERE id IN (90,91)"))
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert is_compacted_payload(review[0]) and is_compacted_payload(review[1])
    assert review[2] == "[]"
    assert not is_compacted_payload(category[0])
    assert is_compacted_payload(fields[0])
    assert is_compacted_payload(rejected[90])
    assert not is_compacted_payload(rejected[91])


def test_completed_title_only_workflow_keeps_only_title_category_and_primary_image(tmp_path):
    database = _database(tmp_path)
    options = {
        "regenerationOptions": {
            "optimizeTitle": True,
            "reevaluateCategory": False,
            "refreshSupplier": False,
        }
    }
    with sqlite3.connect(database) as conn:
        conn.execute(
            "UPDATE ebayAssistedPublicationWorkflows SET feeEstimateJson=? WHERE listingDraftId=1",
            (_encode(options),),
        )
        before = conn.execute(
            "SELECT LENGTH(proposedSnapshotJson)+LENGTH(currentSnapshotJson) "
            "FROM ebayListingDrafts WHERE id=1"
        ).fetchone()[0]

    stats = compact_completed_title_only_payloads(database=database)

    with sqlite3.connect(database) as conn:
        proposed, current = conn.execute(
            "SELECT proposedSnapshotJson,currentSnapshotJson FROM ebayListingDrafts WHERE id=1"
        ).fetchone()
        review = conn.execute(
            "SELECT proposedSnapshotJson,finalSnapshotJson FROM ebayDraftReviewEvents "
            "WHERE listingDraftId=1"
        ).fetchone()
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    for raw in (proposed, current, *review):
        snapshot = json.loads(raw)
        assert snapshot["proposal"]["title"] == "Listing 1"
        assert snapshot["proposal"]["description"] == ""
        assert snapshot["proposal"]["aspects"] == []
        assert snapshot["proposal"]["images"] == ["https://example.test/1.jpg"]
        assert snapshot["category"]["selected_category_id"] == "123"
    assert sum(item.bytes_saved for item in stats) > 0
    assert len(proposed) + len(current) < before


def test_compaction_is_idempotent_and_hashes_exact_original_text(tmp_path):
    database = _database(tmp_path)
    original = _payloads(database, 1)["offer"]
    expected_hash = hashlib.sha256(original.encode("utf-8")).hexdigest()
    first = compact_workflow_payloads(database=database, now=NOW)
    first_value = _payloads(database, 1)["offer"]
    second = compact_workflow_payloads(database=database, now=NOW)

    assert json.loads(first_value)["_compacted"]["sha256"] == expected_hash
    assert _payloads(database, 1)["offer"] == first_value
    assert sum(item.rows for item in first) > 0
    assert sum(item.rows for item in second) == 0
    proof = compact_proof_json(original, reason="workflow_completed", compacted_at=NOW)
    assert proof == compact_proof_json(original, reason="workflow_completed", compacted_at=NOW)
    assert len(proof.encode("utf-8")) < 256


def test_transaction_rolls_back_every_table_on_failure(tmp_path):
    database = _database(tmp_path)
    before = _payloads(database, 1)
    with sqlite3.connect(database) as conn:
        conn.execute(
            """CREATE TRIGGER reject_review_compaction BEFORE UPDATE ON ebayDraftReviewEvents
               BEGIN SELECT RAISE(ABORT, 'test rollback'); END"""
        )

    with pytest.raises(sqlite3.IntegrityError, match="test rollback"):
        compact_workflow_payloads(database=database, now=NOW)

    assert _payloads(database, 1) == before


def test_runtime_readers_use_canonical_and_current_after_compaction(tmp_path):
    database = _database(tmp_path)
    before_events = list_draft_review_events(1, database=database)
    compact_workflow_payloads(database=database, now=NOW)

    stored = get_product_source(11, database=database)
    assert stored is not None
    assert stored.raw_payload["source_price"] == "12.34"
    assert canonical_product_from_stored(stored).title == "Canonical 1"
    draft = get_listing_draft(1, database=database)
    assert draft is not None
    assert draft.proposed_snapshot == draft.current_snapshot
    assert list_draft_review_events(1, database=database) == before_events
    assert refresh_capture_would_degrade(
        stored.raw_payload,
        {
            **stored.canonical_payload,
            "supplier_layout": {"blocks": [{"text": "a"}, {"text": "b"}], "specs": []},
        },
        {"source_price": None},
        stored.canonical_payload,
    )


def test_category_cache_is_kept_and_compacted_fields_cannot_be_cache(tmp_path):
    database = _database(tmp_path)
    compact_workflow_payloads(database=database, now=NOW)

    category = get_latest_validated_llm_run(11, "CATEGORY", "1" * 64, database=database)
    fields = get_latest_validated_llm_run(11, "FIELDS", "f" * 64, database=database)
    assert category is not None
    assert fields is None


def test_completed_confirmation_is_read_only_even_with_compacted_pending_payloads(tmp_path, monkeypatch):
    database = _database(tmp_path)
    compact_workflow_payloads(database=database, now=NOW)
    stored = get_listing_draft(1, database=database)
    assert stored is not None
    monkeypatch.setattr(assisted_publication_service, "require_pending_offer_enabled", lambda: None)

    class ForbiddenClient:
        def __init__(self, *args, **kwargs):
            raise AssertionError("no eBay client may be created for COMPLETED")

    monkeypatch.setattr(assisted_publication_service, "EbayPendingOfferClient", ForbiddenClient)
    result = assisted_publication_service.confirm_assisted_publication(stored, database=database)

    assert result["stage"] == "COMPLETED"
    assert result["listingId"] == "9001"
    assert result["availableQuantity"] == 1
    assert result["stockStatus"] == "Suiveur"


def test_validated_active_draft_can_reopen_and_pending_payload_stays_full(tmp_path):
    database = _database(tmp_path)
    compact_workflow_payloads(database=database, now=NOW)

    reopened = reopen_validated_listing_draft(2, database=database)
    assert reopened.status == "NEEDS_REVIEW"
    assert not is_compacted_payload(_payloads(database, 2)["offer"])


def test_dry_run_is_read_only_and_reports_exact_candidate_set(tmp_path):
    database = _database(tmp_path)
    before = database.read_bytes()
    stats = dry_run_workflow_payload_compaction(database, now=NOW)

    assert database.read_bytes() == before
    by_table = {item.table: item for item in stats}
    assert by_table["ebayPendingReviewOffers"].rows == 1
    assert by_table["ebayProductDrafts"].rows == 0
    assert by_table["ebayLlmRuns"].rows == 2  # completed FIELDS + old REJECTED
    assert all(item.bytes_after <= item.bytes_before for item in stats)
