import json
import sqlite3

from projects.seller_workspace.services.system_health import build_system_health


NOW = 1_800_000_000


def _database(tmp_path):
    path = tmp_path / "health.db"
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE products (id INTEGER PRIMARY KEY, title TEXT, url TEXT);
            CREATE TABLE listings (shopId INTEGER, productId INTEGER, ebayId TEXT);
            CREATE TABLE supplierMonitorJobs (
                id INTEGER PRIMARY KEY, productId INTEGER, shopId INTEGER,
                provider TEXT, status TEXT, attemptCount INTEGER,
                lastErrorCode TEXT, lastErrorMessage TEXT,
                created INTEGER, updated INTEGER
            );
            CREATE TABLE supplierMonitorObservations (
                id INTEGER PRIMARY KEY, applyStatus TEXT, receivedAt INTEGER
            );
            CREATE TABLE ebaySyncRuns (
                id INTEGER PRIMARY KEY, shopId INTEGER, mode TEXT, status TEXT,
                errorSummary TEXT, startedAt INTEGER, finishedAt INTEGER
            );
            CREATE TABLE ebayActivityEvents (id INTEGER PRIMARY KEY, action TEXT, created INTEGER);
            CREATE TABLE ebayBulkJobs (
                id INTEGER PRIMARY KEY, status TEXT, created INTEGER, updated INTEGER
            );
            CREATE TABLE ebayDiscoveredListings (shopId INTEGER, marketplaceId TEXT, remoteState TEXT);
            CREATE TABLE shopEbayAccounts (shopId INTEGER, enabled INTEGER);
            CREATE TABLE ebayListingTrafficDays (
                shopId INTEGER, marketplaceId TEXT, day TEXT, status TEXT, updated INTEGER
            );
            """
        )
    return path


def _history(tmp_path, alerts=None, *, name="storage.json", timestamp=NOW):
    path = tmp_path / name
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "snapshots": [
                    {
                        "timestamp": timestamp,
                        "alerts": alerts or [],
                        "filesystem": {"usedPercent": 50, "freeBytes": 1000},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    return path


def test_current_storage_snapshot_replaces_resolved_daily_alert(tmp_path):
    database = _database(tmp_path)
    critical = {
        "severity": "CRITICAL",
        "check": "retention",
        "resource": "supplier_monitor",
        "current": 7348,
        "reason": "data age exceeds retention plus two grace periods",
    }
    history = _history(tmp_path, [critical])
    _history(
        tmp_path,
        [],
        name="sqlite-storage-health-current.json",
        timestamp=NOW + 60,
    )

    health = build_system_health(database, storage_history=history, now=NOW + 60)

    assert health["status"] == "healthy"
    assert health["issueCount"] == 0
    assert health["metrics"]["storage"]["snapshotAt"] == "2027-01-15T08:01:00Z"


def test_health_groups_repeated_supplier_failure_globally(tmp_path):
    database = _database(tmp_path)
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO products VALUES (42,'Product','https://supplier.test/p/42')"
        )
        connection.executemany(
            "INSERT INTO listings VALUES (?,?,?)",
            ((1, 42, "111"), (11, 42, "222")),
        )
        connection.execute(
            """INSERT INTO supplierMonitorJobs VALUES
               (1,42,1,'vevor','needs_action',31,'UNCONFIRMED','HTTP 404',?,?)""",
            (NOW - 3600, NOW - 60),
        )

    health = build_system_health(database, storage_history=_history(tmp_path), now=NOW)

    assert health["scope"] == "system"
    assert health["score"] == 90
    assert health["status"] == "warning"
    assert health["issueCount"] == 1
    issue = health["issues"][0]
    assert issue["occurrences"] == 31
    assert issue["penalty"] == 10
    assert issue["details"]["shopIds"] == [1, 11]
    assert issue["details"]["ebayIds"] == ["111", "222"]


def test_recovered_transport_is_visible_but_does_not_reduce_score(tmp_path):
    database = _database(tmp_path)
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO ebayActivityEvents VALUES (1,'supplier_monitor_transport_recovered',?)",
            (NOW - 60,),
        )
        connection.execute(
            "INSERT INTO ebaySyncRuns VALUES (1,1,'api','completed',NULL,?,?)",
            (NOW - 120, NOW - 60),
        )

    health = build_system_health(database, storage_history=_history(tmp_path), now=NOW)

    assert health["score"] == 100
    assert health["status"] == "healthy"
    assert health["metrics"]["synchronization"]["transportRecoveries24h"] == 1
    assert health["metrics"]["synchronization"]["ebayCompleted24h"] == 1


def test_storage_warning_and_critical_have_documented_penalties(tmp_path):
    database = _database(tmp_path)
    warning = {
        "severity": "WARNING",
        "check": "filesystem_usage",
        "resource": "/data",
        "current": 86,
        "reason": ">= 85%",
    }
    critical = {**warning, "severity": "CRITICAL", "current": 95, "reason": ">= 92%"}

    warning_health = build_system_health(
        database, storage_history=_history(tmp_path, [warning]), now=NOW
    )
    critical_health = build_system_health(
        database, storage_history=_history(tmp_path, [critical]), now=NOW
    )

    assert (warning_health["score"], warning_health["status"]) == (90, "warning")
    assert (critical_health["score"], critical_health["status"]) == (65, "critical")


def test_recent_stalled_bulk_jobs_are_grouped(tmp_path):
    database = _database(tmp_path)
    with sqlite3.connect(database) as connection:
        connection.executemany(
            "INSERT INTO ebayBulkJobs VALUES (?,?,?,?)",
            (
                (1, "running", NOW - 3600 * 4, NOW - 3600 * 3),
                (2, "queued", NOW - 3600 * 5, NOW - 3600 * 4),
                (3, "running", NOW - 10 * 24 * 3600, NOW - 9 * 24 * 3600),
            ),
        )

    health = build_system_health(database, storage_history=_history(tmp_path), now=NOW)

    assert health["issueCount"] == 1
    assert health["issues"][0]["code"] == "ebay_bulk_jobs_stalled"
    assert health["issues"][0]["occurrences"] == 2
    assert health["metrics"]["synchronization"]["stalledBulkJobs"] == 2
