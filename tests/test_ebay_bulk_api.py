import sqlite3

from flask import Flask

from projects.seller_workspace.services.ebay.listing.bulk_api import init_app


def _app(tmp_path):
    database = tmp_path / "bulk-api.db"
    with sqlite3.connect(database) as conn:
        conn.execute("CREATE TABLE shopParameters (shopId INTEGER PRIMARY KEY, token TEXT NOT NULL)")
        conn.execute("INSERT INTO shopParameters VALUES (1, 'secret')")
        conn.executescript(
            """
            CREATE TABLE products (id INTEGER PRIMARY KEY, title TEXT, url TEXT);
            CREATE TABLE listings (shopId INTEGER, productId INTEGER, ebayId TEXT);
            CREATE TABLE ebayDiscoveredListings (
                shopId INTEGER, ebayId TEXT, marketplaceId TEXT, title TEXT,
                remoteState TEXT, linkStatus TEXT, created INTEGER
            );
            CREATE TABLE ebayListingRegenerations (
                shopId INTEGER NOT NULL, ebayId TEXT NOT NULL, regeneratedAt INTEGER NOT NULL,
                PRIMARY KEY (shopId, ebayId)
            );
            """
        )
    app = Flask(__name__)
    app.config.update(TESTING=True, EBAY_LISTING_DATABASE=str(database))
    init_app(app)
    return app


def _add_regenerable_listings(app, count, *, start=1):
    database = app.config["EBAY_LISTING_DATABASE"]
    with sqlite3.connect(database) as conn:
        for number in range(start, start + count):
            ebay_id = str(370000000000 + number)
            conn.execute(
                "INSERT INTO products(id, title, url) VALUES (?, ?, ?)",
                (number, f"Product {number}", f"https://supplier.test/{number}"),
            )
            conn.execute(
                "INSERT INTO listings(shopId, productId, ebayId) VALUES (1, ?, ?)",
                (number, ebay_id),
            )
            conn.execute(
                """
                INSERT INTO ebayDiscoveredListings
                    (shopId, ebayId, marketplaceId, title, remoteState, linkStatus, created)
                VALUES (1, ?, 'EBAY_FR', ?, 'active', 'linked', ?)
                """,
                (ebay_id, f"Listing {number}", number),
            )


def _headers(token="secret"):
    return {"Authorization": f"Bearer {token}"}


def test_title_campaign_enqueues_every_eligible_listing_without_limit(tmp_path):
    app = _app(tmp_path)
    _add_regenerable_listings(app, 75)
    client = app.test_client()

    response = client.post(
        "/api/ebay/title-optimization-campaign",
        headers=_headers(),
        json={"shopId": 1},
    )

    assert response.status_code == 201
    campaign = response.get_json()["campaign"]
    assert campaign["campaignType"] == "title_powerup"
    assert campaign["totalCount"] == 75
    assert campaign["remainingCount"] == 75
    assert campaign["campaignCriteria"]["continuousRescan"] is True
    assert "items" not in campaign
    first = client.post(
        f"/api/ebay/bulk-jobs/{campaign['id']}/claim",
        headers=_headers(),
        json={"shopId": 1, "workerId": "browser-a"},
    ).get_json()
    second = client.post(
        f"/api/ebay/bulk-jobs/{campaign['id']}/claim",
        headers=_headers(),
        json={"shopId": 1, "workerId": "browser-b"},
    ).get_json()
    assert first["item"]["itemKey"] != second["item"]["itemKey"]
    assert "items" not in first["job"]


def test_description_campaign_enqueues_all_with_strict_description_scope(tmp_path):
    app = _app(tmp_path)
    _add_regenerable_listings(app, 75)
    client = app.test_client()

    response = client.post(
        "/api/ebay/description-restoration-campaign",
        headers=_headers(),
        json={"shopId": 1},
    )

    assert response.status_code == 201
    campaign = response.get_json()["campaign"]
    assert campaign["campaignType"] == "supplier_description_restore_20261130"
    assert campaign["totalCount"] == 75
    claimed = client.post(
        f"/api/ebay/bulk-jobs/{campaign['id']}/claim",
        headers=_headers(),
        json={"shopId": 1, "workerId": "browser-a"},
    ).get_json()["item"]
    assert claimed["payload"]["regenerationOptions"] == {
        "optimizeTitle": False,
        "reevaluateCategory": False,
        "regenerateDescription": True,
        "refreshSupplier": True,
        "humanReview": False,
    }


def test_title_campaign_promotes_active_legacy_batch_without_losing_lease(tmp_path):
    app = _app(tmp_path)
    _add_regenerable_listings(app, 3)
    client = app.test_client()
    first_ebay_id = str(370000000001)
    legacy = client.post("/api/ebay/bulk-jobs", headers=_headers(), json={
        "shopId": 1,
        "kind": "regenerate",
        "items": [{"ebayId": first_ebay_id, "url": "https://supplier.test/1"}],
    }).get_json()["job"]
    leased = client.post(
        f"/api/ebay/bulk-jobs/{legacy['id']}/claim",
        headers=_headers(),
        json={"shopId": 1, "workerId": "legacy-browser"},
    ).get_json()["item"]
    with sqlite3.connect(app.config["EBAY_LISTING_DATABASE"]) as conn:
        conn.execute(
            """
            INSERT INTO ebayListingTitleOptimizations
                (shopId, ebayId, optimizedAt, source)
            VALUES (1, ?, 1795906801, 'earlier_title_batch')
            """,
            (str(370000000002),),
        )

    response = client.post(
        "/api/ebay/title-optimization-campaign",
        headers=_headers(),
        json={"shopId": 1},
    )

    assert response.status_code == 200
    campaign = response.get_json()["campaign"]
    assert campaign["id"] == legacy["id"]
    assert campaign["campaignType"] == "title_powerup"
    assert campaign["promotedLegacyJob"] is True
    assert campaign["totalCount"] == 3
    assert campaign["leasedCount"] == 1
    assert campaign["succeededCount"] == 1
    assert campaign["remainingCount"] == 2
    completed = client.post(
        f"/api/ebay/bulk-job-items/{leased['id']}/complete",
        headers=_headers(),
        json={
            "shopId": 1,
            "workerId": "legacy-browser",
            "correlationId": leased["correlationId"],
            "stage": "completed",
        },
    )
    assert completed.status_code == 200


def test_bulk_api_accepts_500_items_and_rejects_501(tmp_path):
    client = _app(tmp_path).test_client()
    accepted = client.post("/api/ebay/bulk-jobs", headers=_headers(), json={
        "shopId": 1,
        "kind": "create",
        "items": [{"url": f"https://supplier/{number}"} for number in range(500)],
    })
    assert accepted.status_code == 201

    rejected = client.post("/api/ebay/bulk-jobs", headers=_headers(), json={
        "shopId": 1,
        "kind": "create",
        "items": [{"url": f"https://supplier/{number}"} for number in range(501)],
    })
    assert rejected.status_code == 400
    assert "500" in rejected.get_json()["error"]


def test_bulk_api_full_item_lifecycle_and_kpi(tmp_path):
    client = _app(tmp_path).test_client()
    created = client.post("/api/ebay/bulk-jobs", headers=_headers(), json={
        "shopId": 1, "kind": "regenerate",
        "items": [{"ebayId": "1", "url": "https://supplier/1"}, {"ebayId": "2", "url": "https://supplier/2"}],
    })
    assert created.status_code == 201
    job_id = created.get_json()["job"]["id"]
    claimed = client.post(f"/api/ebay/bulk-jobs/{job_id}/claim", headers=_headers(),
                          json={"shopId": 1, "workerId": "chrome-a"}).get_json()["item"]
    failed = client.post(f"/api/ebay/bulk-job-items/{claimed['id']}/fail", headers=_headers(), json={
        "shopId": 1, "workerId": "chrome-a", "correlationId": claimed["correlationId"],
        "stage": "capture", "message": "supplier page not found (HTTP 404)", "durationMs": 18,
    })
    assert failed.status_code == 200
    assert failed.get_json()["job"]["itemDisposition"] == "failed"
    second = client.post(f"/api/ebay/bulk-jobs/{job_id}/claim", headers=_headers(),
                         json={"shopId": 1, "workerId": "chrome-a"}).get_json()["item"]
    completed = client.post(f"/api/ebay/bulk-job-items/{second['id']}/complete", headers=_headers(), json={
        "shopId": 1, "workerId": "chrome-a", "correlationId": second["correlationId"],
        "stage": "published", "durationMs": 100,
    })
    assert completed.status_code == 200
    job = client.get(f"/api/ebay/bulk-jobs/{job_id}?shopId=1", headers=_headers()).get_json()["job"]
    assert job["status"] == "completed_with_errors"
    assert job["successRate"] == 50.0


def test_bulk_api_joins_an_active_shared_regeneration_queue(tmp_path):
    client = _app(tmp_path).test_client()
    first = client.post("/api/ebay/bulk-jobs", headers=_headers(), json={
        "shopId": 1,
        "kind": "regenerate",
        "joinActive": True,
        "requestId": "browser-a",
        "items": [{"ebayId": "1"}, {"ebayId": "2"}],
    }).get_json()["job"]
    joined = client.post("/api/ebay/bulk-jobs", headers=_headers(), json={
        "shopId": 1,
        "kind": "regenerate",
        "joinActive": True,
        "requestId": "browser-b",
        "items": [{"ebayId": "3"}],
    }).get_json()["job"]

    assert joined["id"] == first["id"]
    assert joined["joinedExisting"] is True
    assert [item["itemKey"] for item in joined["items"]] == ["1", "2"]


def test_bulk_api_auth_and_lease_conflict(tmp_path):
    client = _app(tmp_path).test_client()
    assert client.post("/api/ebay/bulk-jobs", headers=_headers("bad"), json={
        "shopId": 1, "kind": "create", "items": [{"url": "https://supplier/1"}],
    }).status_code == 401
    job = client.post("/api/ebay/bulk-jobs", headers=_headers(), json={
        "shopId": 1, "kind": "create", "items": [{"url": "https://supplier/1"}],
    }).get_json()["job"]
    item = client.post(f"/api/ebay/bulk-jobs/{job['id']}/claim", headers=_headers(),
                       json={"shopId": 1, "workerId": "worker-a"}).get_json()["item"]
    conflict = client.post(f"/api/ebay/bulk-job-items/{item['id']}/complete", headers=_headers(), json={
        "shopId": 1, "workerId": "worker-b", "correlationId": item["correlationId"],
    })
    assert conflict.status_code == 409


def test_bulk_api_global_error_blocks_then_operator_requeues(tmp_path):
    client = _app(tmp_path).test_client()
    job = client.post("/api/ebay/bulk-jobs", headers=_headers(), json={
        "shopId": 1, "kind": "create", "items": [{"url": "https://supplier/1"}],
    }).get_json()["job"]
    item = client.post(f"/api/ebay/bulk-jobs/{job['id']}/claim", headers=_headers(),
                       json={"shopId": 1, "workerId": "worker"}).get_json()["item"]
    blocked = client.post(f"/api/ebay/bulk-job-items/{item['id']}/fail", headers=_headers(), json={
        "shopId": 1, "workerId": "worker", "correlationId": item["correlationId"],
        "code": "oauth_refresh_failed", "message": "token revoked", "stage": "publish",
    }).get_json()["job"]
    assert blocked["status"] == "blocked"
    requeued = client.post(f"/api/ebay/bulk-jobs/{job['id']}/retry-failed", headers=_headers(),
                           json={"shopId": 1}).get_json()["job"]
    assert requeued["status"] == "queued"


def test_bulk_api_records_and_reads_intermediate_capture_events(tmp_path):
    client = _app(tmp_path).test_client()
    job = client.post("/api/ebay/bulk-jobs", headers=_headers(), json={
        "shopId": 1, "kind": "regenerate", "items": [{"ebayId": "123"}],
    }).get_json()["job"]
    item = client.post(f"/api/ebay/bulk-jobs/{job['id']}/claim", headers=_headers(), json={
        "shopId": 1, "workerId": "browser-a",
    }).get_json()["item"]

    recorded = client.post(
        f"/api/ebay/bulk-job-items/{item['id']}/event",
        headers=_headers(),
        json={
            "shopId": 1,
            "workerId": "browser-a",
            "correlationId": item["correlationId"],
            "eventType": "capture_attempt_failed",
            "stage": "dom_capture",
            "message": "attempt=1/4; tab_id=8; error=missing image",
            "durationMs": 321,
        },
    )
    assert recorded.status_code == 200

    response = client.get(
        f"/api/ebay/bulk-jobs/{job['id']}/events?shopId=1",
        headers=_headers(),
    )
    assert response.status_code == 200
    event = response.get_json()["events"][-1]
    assert event["eventType"] == "capture_attempt_failed"
    assert event["correlationId"] == item["correlationId"]
    assert event["durationMs"] == 321


def test_bulk_api_retries_only_the_selected_failed_item(tmp_path):
    client = _app(tmp_path).test_client()
    job = client.post("/api/ebay/bulk-jobs", headers=_headers(), json={
        "shopId": 1,
        "kind": "regenerate",
        "items": [{"ebayId": "1"}, {"ebayId": "2"}],
    }).get_json()["job"]
    failed_ids = []
    for number in range(2):
        item = client.post(
            f"/api/ebay/bulk-jobs/{job['id']}/claim",
            headers=_headers(),
            json={"shopId": 1, "workerId": "browser-a"},
        ).get_json()["item"]
        failed_ids.append(item["id"])
        response = client.post(
            f"/api/ebay/bulk-job-items/{item['id']}/fail",
            headers=_headers(),
            json={
                "shopId": 1,
                "workerId": "browser-a",
                "correlationId": item["correlationId"],
                "code": "operator_action_required",
                "message": f"prompt failure {number}",
                "stage": "chatgpt",
            },
        )
        assert response.status_code == 200

    retried = client.post(
        f"/api/ebay/bulk-job-items/{failed_ids[1]}/retry",
        headers=_headers(),
        json={"shopId": 1},
    )

    assert retried.status_code == 200
    assert retried.get_json()["job"]["needsActionCount"] == 1
    claimed = client.post(
        f"/api/ebay/bulk-jobs/{job['id']}/claim",
        headers=_headers(),
        json={"shopId": 1, "workerId": "browser-a"},
    ).get_json()["item"]
    assert claimed["id"] == failed_ids[1]
