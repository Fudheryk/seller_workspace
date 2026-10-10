from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]


def test_supplier_capture_routes_accept_the_application_payload_limit():
    config = (
        ROOT / "projects" / "seller_workspace" / "scripts" / "nginx-project-http.conf"
    ).read_text(encoding="utf-8")

    for route in (
        "/api/ebay/listing-sources",
        "/api/shops/listings/source-association",
    ):
        location = config.split(f"location = {route} {{", 1)[1].split("}", 1)[0]
        assert "client_max_body_size 12m;" in location
        assert "proxy_pass http://127.0.0.1:5000;" in location
