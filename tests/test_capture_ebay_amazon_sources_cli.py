import argparse
import importlib.util
from pathlib import Path

from projects.seller_workspace.providers.amazon.client import SimpleResponse

SCRIPT = (
    Path(__file__).parents[3]
    / "projects"
    / "seller_workspace"
    / "scripts"
    / "maintenance"
    / "capture_ebay_amazon_sources.py"
)
SPEC = importlib.util.spec_from_file_location("capture_ebay_amazon_sources", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)


HTML = """
<span id="productTitle">Test product</span>
<div id="feature-bullets"><li><span class="a-list-item">Useful fact</span></li></div>
<img id="landingImage" src="https://m.media-amazon.com/images/I/main.jpg" />
"""


def test_cli_batch_reports_success_and_failure_without_ebay_write(monkeypatch, tmp_path):
    urls_file = tmp_path / "urls.txt"
    urls_file.write_text(
        "https://www.amazon.co.uk/dp/B0FXG8GV2B\n"
        "https://www.amazon.co.uk/dp/B098XNBV6Q\n",
        encoding="utf-8",
    )

    def fetch(url, max_retries):
        assert max_retries == 1
        if "B098" in url:
            return SimpleResponse(503, "unavailable")
        return SimpleResponse(200, HTML)

    monkeypatch.setattr(MODULE, "fetch_with_retry", fetch)
    args = argparse.Namespace(
        url=[],
        urls_file=urls_file,
        persist=False,
        database=str(tmp_path / "database.db"),
        max_retries=1,
        output_json=tmp_path / "report.json",
    )

    assert MODULE.run(args) == 1
    report = __import__("json").loads(args.output_json.read_text(encoding="utf-8"))
    assert report["requested"] == 2
    assert report["canonicalized"] == 1
    assert report["failed"] == 1
    assert report["items"][0]["source"]["source_id"] == "B0FXG8GV2B"


def test_cli_normalizes_markdown_url_before_selecting_amazon_network_route():
    assert MODULE.load_urls(
        ["[https://www.amazon.co.uk/dp/B0FXG8GV2B](https://www.amazon.co.uk/dp/B0FXG8GV2B)"],
        None,
    ) == ("https://www.amazon.co.uk/dp/B0FXG8GV2B",)
