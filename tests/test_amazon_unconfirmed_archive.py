import gzip
import json

import projects.seller_workspace.product.unconfirmed_archive as archive


def observation(html, *, result_code="AMAZON_CAPTCHA"):
    return {
        "observed_at": 1000,
        "result_code": result_code,
        "http_status": 200,
        "availability_text": "",
        "_source_html": html,
    }


def test_unconfirmed_archive_keeps_both_compressed_sources_and_metadata(tmp_path):
    capture = archive.archive_amazon_unconfirmed(
        product_id=42,
        url="https://www.amazon.co.uk/dp/TEST",
        observations=[observation("<html>first</html>"), observation("<html>second</html>")],
        decision_reason="technical_responses_only",
        now=2000,
        archive_dir=tmp_path,
    )

    with gzip.open(capture / "attempt-1.html.gz", "rt", encoding="utf-8") as source:
        assert source.read() == "<html>first</html>"
    with gzip.open(capture / "attempt-2.html.gz", "rt", encoding="utf-8") as source:
        assert source.read() == "<html>second</html>"
    metadata = json.loads((capture / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["product_id"] == 42
    assert metadata["decision_reason"] == "technical_responses_only"
    assert metadata["attempts"][0]["source_file"] == "attempt-1.html.gz"
    assert "_source_html" not in metadata["attempts"][0]
    assert archive.list_captures(product_id=42, archive_dir=tmp_path)[0]["capture_path"] == str(capture)


def test_archive_cleanup_removes_expired_captures(tmp_path, monkeypatch):
    monkeypatch.setattr(archive, "RETENTION_DAYS", 14)
    archive.archive_amazon_unconfirmed(
        product_id=42,
        url="https://www.amazon.co.uk/dp/OLD",
        observations=[observation("old")],
        decision_reason="old",
        now=1000,
        archive_dir=tmp_path,
    )

    result = archive.maintain_archive(now=1000 + 15 * 86400, archive_dir=tmp_path)

    assert result["removed"] == 1
    assert archive.list_captures(archive_dir=tmp_path) == []
