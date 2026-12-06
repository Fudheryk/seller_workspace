import sqlite3

from flask import Flask

from projects.seller_workspace.services.ebay.listing.optimization_api import init_app
from projects.seller_workspace.services.ebay.listing.optimization_campaign import (
    SourceListing,
    create_optimization_campaign,
    synchronize_source_listings,
)
from projects.seller_workspace.services.ebay.listing.schema import TAXONOMY_CACHE_SCHEMA


def _app(tmp_path):
    database = tmp_path / "api.db"
    with sqlite3.connect(database) as conn:
        conn.execute("CREATE TABLE shopParameters (shopId INTEGER, token TEXT)")
        conn.execute("INSERT INTO shopParameters VALUES (1,'secret')")
        conn.executescript(TAXONOMY_CACHE_SCHEMA)
        conn.execute("INSERT INTO ebayTaxonomyTrees VALUES ('EBAY_FR','71','v1',100)")
        conn.execute(
            """
            INSERT INTO ebayTaxonomyCategories
                (marketplaceId,categoryId,categoryTreeVersion,parentCategoryId,name,pathJson,
                 level,leaf,confirmed,cachedAt)
            VALUES ('EBAY_FR','0','v1',NULL,'Racine','["Racine"]',0,0,1,100)
            """
        )
        conn.execute(
            """
            INSERT INTO ebayTaxonomyCategories
                (marketplaceId,categoryId,categoryTreeVersion,parentCategoryId,name,pathJson,
                 level,leaf,confirmed,cachedAt)
            VALUES ('EBAY_FR','123','v1','0','Outils','["Racine","Outils"]',1,1,1,100)
            """
        )
        conn.execute("INSERT INTO ebayTaxonomyAspectCaches VALUES ('EBAY_FR','123','v1',100)")
    synchronize_source_listings(
        1,
        [SourceListing(
            ebay_id="123456789012", marketplace_id="EBAY_FR", category_id="123",
            title="VEVOR Outil atelier", description_html="<p>Description</p>",
            aspects={}, sku="SKU-1", category_name="Outils",
        )],
        database=database,
    )
    campaign = create_optimization_campaign(1, "model-test", database=database)
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.config["EBAY_LISTING_DATABASE"] = database
    init_app(app)
    return app, campaign


def test_campaign_status_requires_shop_token(tmp_path):
    app, campaign = _app(tmp_path)
    client = app.test_client()

    unauthorized = client.get(
        f"/api/ebay/listing-optimization-campaigns/{campaign['id']}?shopId=1"
    )
    response = client.get(
        f"/api/ebay/listing-optimization-campaigns/{campaign['id']}?shopId=1",
        headers={"Authorization": "Bearer secret"},
    )

    assert unauthorized.status_code == 401
    assert response.status_code == 200
    assert response.get_json()["campaign"]["totalListings"] == 1


def test_automatic_options_response_includes_extension_cors_headers(tmp_path):
    app, campaign = _app(tmp_path)
    response = app.test_client().options(
        f"/api/ebay/listing-optimization-campaigns/{campaign['id']}/audit-start"
    )

    assert response.status_code in {200, 204}
    assert response.headers["Access-Control-Allow-Origin"] == "*"
    assert "POST" in response.headers["Access-Control-Allow-Methods"]


def test_extension_can_claim_shared_analysis_batch_with_taxonomy(tmp_path, monkeypatch):
    app, campaign = _app(tmp_path)
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.listing.optimization_api.build_category_title_prompt",
        lambda batch, taxonomy: "prompt catégorie test",
    )
    response = app.test_client().post(
        f"/api/ebay/listing-optimization-campaigns/{campaign['id']}/claim-analysis",
        json={"shopId": 1, "workerId": "extension-machine-a"},
        headers={"Authorization": "Bearer secret"},
    )

    assert response.status_code == 200
    batch = response.get_json()["batch"]
    assert batch["items"][0]["ebayId"] == "123456789012"
    assert batch["taxonomyReference"]["currentCategory"]["path"] == ["Racine", "Outils"]
    assert batch["taxonomyReference"]["categoriesFile"].endswith("EBAY_FR/categories.csv")
    assert batch["categoryPrompt"] == "prompt catégorie test"


def test_extension_can_release_failed_batch_immediately(tmp_path, monkeypatch):
    app, campaign = _app(tmp_path)
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.listing.optimization_api.build_category_title_prompt",
        lambda batch, taxonomy: "prompt",
    )
    client = app.test_client()
    claimed = client.post(
        f"/api/ebay/listing-optimization-campaigns/{campaign['id']}/claim-analysis",
        json={"shopId": 1, "workerId": "extension-a"},
        headers={"Authorization": "Bearer secret"},
    ).get_json()["batch"]

    released = client.post(
        f"/api/ebay/listing-optimization-campaigns/{campaign['id']}/release-analysis",
        json={
            "shopId": 1,
            "batchId": claimed["batchId"],
            "leaseOwner": claimed["leaseOwner"],
            "error": "ChatGPT timeout",
        },
        headers={"Authorization": "Bearer secret"},
    )

    assert released.status_code == 200


def test_review_api_lists_proposals_and_rejects_selection(tmp_path, monkeypatch):
    app, campaign = _app(tmp_path)
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.listing.optimization_api.build_category_title_prompt",
        lambda batch, taxonomy: "prompt",
    )
    client = app.test_client()
    headers = {"Authorization": "Bearer secret"}
    claimed = client.post(
        f"/api/ebay/listing-optimization-campaigns/{campaign['id']}/claim-analysis",
        json={"shopId": 1, "workerId": "extension-a"}, headers=headers,
    ).get_json()["batch"]
    client.post(
        f"/api/ebay/listing-optimization-campaigns/{campaign['id']}/submit-analysis",
        json={
            "shopId": 1,
            "batchId": claimed["batchId"],
            "leaseOwner": claimed["leaseOwner"],
            "proposals": [{
                "ebayId": "123456789012",
                "changes": {
                    "title": "VEVOR Outil atelier professionnel robuste et complet pour travaux précis"
                },
            }],
        },
        headers=headers,
    )

    review = client.get(
        f"/api/ebay/listing-optimization-campaigns/{campaign['id']}/proposals"
        "?shopId=1&status=proposed",
        headers=headers,
    )
    rejected = client.post(
        f"/api/ebay/listing-optimization-campaigns/{campaign['id']}/reject",
        json={"shopId": 1, "ebayIds": ["123456789012"]}, headers=headers,
    )

    assert review.status_code == 200
    assert review.get_json()["review"]["total"] == 1
    assert rejected.status_code == 200
    assert rejected.get_json()["campaign"]["itemCounts"] == {"rejected": 1}


def test_extension_can_record_and_read_exact_chatgpt_audit(tmp_path, monkeypatch):
    app, campaign = _app(tmp_path)
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.listing.optimization_api.build_category_title_prompt",
        lambda batch, taxonomy: "prompt exact",
    )
    client = app.test_client()
    headers = {"Authorization": "Bearer secret"}
    batch = client.post(
        f"/api/ebay/listing-optimization-campaigns/{campaign['id']}/claim-analysis",
        json={"shopId": 1, "workerId": "extension-a"}, headers=headers,
    ).get_json()["batch"]
    started = client.post(
        f"/api/ebay/listing-optimization-campaigns/{campaign['id']}/audit-start",
        json={
            "shopId": 1, "batchId": batch["batchId"],
            "leaseOwner": batch["leaseOwner"], "workerId": "extension-a",
            "phase": "category_title", "prompt": "prompt exact", "startedAtMs": 1000,
        },
        headers=headers,
    )
    interaction_id = started.get_json()["interactionId"]
    completed = client.post(
        f"/api/ebay/listing-optimization-campaigns/{campaign['id']}/audit-complete",
        json={
            "shopId": 1, "interactionId": interaction_id,
            "responseRaw": '{"items":[]}', "responseJson": {"items": []},
            "invalidAttempts": [{"attemptNo": 1, "raw": "oops"}],
            "completedAtMs": 2500,
        },
        headers=headers,
    )
    audit = client.get(
        f"/api/ebay/listing-optimization-campaigns/{campaign['id']}/interactions?shopId=1",
        headers=headers,
    )

    assert started.status_code == 200
    assert completed.status_code == 200
    assert audit.status_code == 200
    assert audit.get_json()["audit"]["items"][0]["prompt"] == "prompt exact"
    assert audit.get_json()["audit"]["items"][0]["retryCount"] == 1
