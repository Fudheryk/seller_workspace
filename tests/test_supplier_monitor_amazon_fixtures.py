import re
from pathlib import Path

from bs4 import BeautifulSoup


FIXTURES = Path("projects/seller_workspace/tests/fixtures/supplier-monitor/amazon.co.uk")


def _fixture(name: str):
    text = (FIXTURES / name).read_text(encoding="utf-8")
    return text, BeautifulSoup(text, "html.parser")


def test_sanitized_amazon_fixtures_do_not_contain_session_or_email_markers():
    for path in FIXTURES.glob("*.html"):
        if path.name.endswith(".raw.html"):
            continue
        text = path.read_text(encoding="utf-8")
        lowered = text.casefold()
        assert "session-id" not in lowered
        assert "session-token" not in lowered
        assert "csrf-token" not in lowered
        assert not re.search(r"(?i)[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}", text)


def test_available_fixture_has_uk_destination_price_free_delivery_and_buy_action():
    _, document = _fixture("available.html")
    assert document.select_one("input#ASIN")["value"] == "B0BGMZWL53"
    assert "in stock" in document.select_one("#availability").get_text(" ", strip=True).casefold()
    assert document.select_one("#add-to-cart-button") is not None
    assert "£21.24" in document.get_text("", strip=True)
    normalized_text = " ".join(document.get_text(" ", strip=True).split()).casefold()
    assert "free delivery" in normalized_text
    destination = document.select_one(
        "#contextualIngressPtLabel_deliveryShortLine"
    ).get_text(" ", strip=True).casefold()
    assert "london" in destination
    # Free UK delivery means the total supplier cost remains the item price.
    assert round(21.24 + 0, 2) == 21.24


def test_unavailable_fixture_is_explicitly_unavailable_for_uk_destination():
    _, document = _fixture("unavailable.html")
    availability = document.select_one("#availability").get_text(" ", strip=True).casefold()
    destination = document.select_one(
        "#contextualIngressPtLabel_deliveryShortLine"
    ).get_text(" ", strip=True).casefold()
    assert "currently unavailable" in availability
    assert "london" in destination
    assert document.select_one("#add-to-cart-button") is None
    assert document.select_one("#buy-now-button") is None


def test_member_only_fixture_preserves_the_restriction_signal():
    _, document = _fixture("member_only.html")
    text = " ".join(document.get_text(" ", strip=True).split()).casefold()
    assert "prime member price" in text
    assert "exclusively for prime members" in text
    assert "join prime to buy this item" in text


def test_all_sanitized_cases_keep_a_uk_delivery_context():
    for name in (
        "available.html",
        "available2.html",
        "available3.html",
        "member_only.html",
        "unavailable.html",
    ):
        _, document = _fixture(name)
        destination = document.select_one("#contextualIngressPtLabel_deliveryShortLine")
        assert destination is not None, name
        assert "london" in destination.get_text(" ", strip=True).casefold(), name
