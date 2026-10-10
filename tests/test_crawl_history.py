import sqlite3
import time

import projects.seller_workspace.product.crawl_history as CH


def _observation(observed_at=None, title="Product"):
    return {
        "observed_at": observed_at or int(time.time()),
        "duration_ms": 123,
        "price": 12.5,
        "quantity": 1,
        "online": 1,
        "result_code": "IN_STOCK",
        "http_status": 200,
        "response_bytes": 5000,
        "captcha": False,
        "uk_context": True,
        "seen_as_uk": True,
        "has_add_to_cart": True,
        "availability_text": "In stock",
        "signal_flags": 195,
        "title": title,
    }


def test_record_observations_creates_queryable_history(tmp_path, monkeypatch):
    history_path = tmp_path / "crawl_history.db"
    monkeypatch.setattr(CH, "HISTORY_DATABASE", str(history_path))
    monkeypatch.setattr(CH, "_LAST_MAINTENANCE", 0.0)

    run_id = CH.record_observations(
        product_id=42,
        provider="amazon",
        observations=[_observation(), {**_observation(), "captcha": True, "result_code": "AMAZON_CAPTCHA"}],
        accepted_attempt=1,
        confidence="high",
        decision_reason="positive_stock_signal",
    )

    with sqlite3.connect(history_path) as conn:
        rows = conn.execute(
            "SELECT run_id, attempt, verification, accepted, result_code, confidence FROM crawl_observations ORDER BY id"
        ).fetchall()
    assert rows == [
        (run_id, 1, 0, 1, "IN_STOCK", "high"),
        (run_id, 2, 1, 0, "AMAZON_CAPTCHA", "high"),
    ]
    assert CH.history_size_bytes() > 0


def test_maintenance_removes_observations_older_than_retention(tmp_path, monkeypatch):
    history_path = tmp_path / "crawl_history.db"
    monkeypatch.setattr(CH, "HISTORY_DATABASE", str(history_path))
    monkeypatch.setattr(CH, "_LAST_MAINTENANCE", time.monotonic())
    old = int(time.time()) - 40 * 86400
    CH.record_observations(1, "amazon", [_observation(old)], 1, "high", "old")
    CH.record_observations(1, "amazon", [_observation()], 1, "high", "recent")

    CH.maintain_history()

    with sqlite3.connect(history_path) as conn:
        reasons = [row[0] for row in conn.execute("SELECT decision_reason FROM crawl_observations")]
    assert reasons == ["recent"]


def test_size_guard_deletes_oldest_rows(tmp_path, monkeypatch):
    history_path = tmp_path / "crawl_history.db"
    monkeypatch.setattr(CH, "HISTORY_DATABASE", str(history_path))
    monkeypatch.setattr(CH, "HISTORY_MAX_BYTES", 1)
    monkeypatch.setattr(CH, "HISTORY_TARGET_BYTES", 1)
    monkeypatch.setattr(CH, "_LAST_MAINTENANCE", 0.0)

    CH.record_observations(1, "amazon", [_observation(title="x" * 1000)], 1, "high", "oversize")

    with sqlite3.connect(history_path) as conn:
        count = conn.execute("SELECT COUNT(*) FROM crawl_observations").fetchone()[0]
    assert count == 0


def test_reliability_report_summarizes_verifications(tmp_path, monkeypatch):
    history_path = tmp_path / "crawl_history.db"
    monkeypatch.setattr(CH, "HISTORY_DATABASE", str(history_path))
    monkeypatch.setattr(CH, "_LAST_MAINTENANCE", time.monotonic())
    CH.record_observations(
        42,
        "amazon",
        [_observation(), {**_observation(), "captcha": True, "result_code": "AMAZON_CAPTCHA"}],
        1,
        "high",
        "verification_in_stock",
    )
    CH.record_observations(99, "vevor", [_observation()], 1, "normal", "single_provider_observation")

    report = CH.reliability_report(days=31, product_id=42)

    assert report["observations"] == 2
    assert report["runs"] == 1
    assert report["verified_runs"] == 1
    assert report["captchas"] == 1
    assert report["captcha_rate"] == 0.5
    assert report["unconfirmed_runs"] == 0
    assert report["result_codes"] == {"AMAZON_CAPTCHA": 1, "IN_STOCK": 1}
    assert report["decisions"] == {"verification_in_stock": 1}
