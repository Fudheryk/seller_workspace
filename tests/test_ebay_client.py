from decimal import Decimal
from xml.etree import ElementTree

import pytest
import requests

from projects.seller_workspace.services.ebay.client import EbayApiError, EbayClient, EbayListingUpdate
from projects.seller_workspace.services.ebay.config import EbayConfig

NS = "urn:ebay:apis:eBLBaseComponents"


class FakeResponse:
    def __init__(self, content=b"", json_data=None, status_code=200):
        self.content = content
        self._json_data = json_data
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")

    def json(self):
        return self._json_data


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.responses.pop(0)


def response_xml(item_ids, ack="Success", error=None):
    root = ElementTree.Element("ReviseInventoryStatusResponse", xmlns=NS)
    ElementTree.SubElement(root, "Ack").text = ack
    if error:
        errors = ElementTree.SubElement(root, "Errors")
        ElementTree.SubElement(errors, "ErrorCode").text = "21916799"
        ElementTree.SubElement(errors, "LongMessage").text = error
    for item_id in item_ids:
        status = ElementTree.SubElement(root, "InventoryStatus")
        ElementTree.SubElement(status, "ItemID").text = item_id
    return ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)


def end_items_response(successes, failures=()):
    root = ElementTree.Element("EndItemsResponse", xmlns=NS)
    ElementTree.SubElement(root, "Ack").text = "Warning" if failures else "Success"
    for item_id in successes:
        container = ElementTree.SubElement(root, "EndItemResponseContainer")
        ElementTree.SubElement(container, "CorrelationID").text = item_id
        ElementTree.SubElement(container, "EndTime").text = "2026-09-03T08:00:00Z"
    for item_id in failures:
        container = ElementTree.SubElement(root, "EndItemResponseContainer")
        ElementTree.SubElement(container, "CorrelationID").text = item_id
        error = ElementTree.SubElement(container, "Errors")
        ElementTree.SubElement(error, "ErrorCode").text = "17"
        ElementTree.SubElement(error, "LongMessage").text = "Listing cannot be ended"
    return ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)


def active_listings_response(items, *, page=1, total_pages=1):
    root = ElementTree.Element("GetSellerListResponse", xmlns=NS)
    ElementTree.SubElement(root, "Ack").text = "Success"
    item_array = ElementTree.SubElement(root, "ItemArray")
    for value in items:
        item = ElementTree.SubElement(item_array, "Item")
        for name, text in value.items():
            if name == "CurrentPrice":
                selling = item.find(f"{{{NS}}}SellingStatus")
                if selling is None:
                    selling = ElementTree.SubElement(item, "SellingStatus")
                price = ElementTree.SubElement(selling, "CurrentPrice")
                price.text = str(text[0])
                price.set("currencyID", text[1])
            elif name == "QuantitySold":
                selling = item.find(f"{{{NS}}}SellingStatus")
                if selling is None:
                    selling = ElementTree.SubElement(item, "SellingStatus")
                ElementTree.SubElement(selling, "QuantitySold").text = str(text)
            elif name == "PrimaryCategory":
                category = ElementTree.SubElement(item, "PrimaryCategory")
                ElementTree.SubElement(category, "CategoryID").text = text[0]
                ElementTree.SubElement(category, "CategoryName").text = text[1]
            elif name == "PictureURLs":
                pictures = ElementTree.SubElement(item, "PictureDetails")
                for url in text:
                    ElementTree.SubElement(pictures, "PictureURL").text = url
            else:
                ElementTree.SubElement(item, name).text = str(text)
    pagination = ElementTree.SubElement(root, "PaginationResult")
    ElementTree.SubElement(pagination, "TotalNumberOfPages").text = str(total_pages)
    ElementTree.SubElement(pagination, "TotalNumberOfEntries").text = str(len(items))
    return ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)


def my_ebay_active_response(items, *, total_pages=1):
    seller_list = ElementTree.fromstring(active_listings_response(items))
    root = ElementTree.Element("GetMyeBaySellingResponse", xmlns=NS)
    ElementTree.SubElement(root, "Ack").text = "Success"
    active = ElementTree.SubElement(root, "ActiveList")
    item_array = seller_list.find(f"{{{NS}}}ItemArray")
    if item_array is not None:
        active.append(item_array)
    pagination = ElementTree.SubElement(active, "PaginationResult")
    ElementTree.SubElement(pagination, "TotalNumberOfPages").text = str(total_pages)
    ElementTree.SubElement(pagination, "TotalNumberOfEntries").text = str(len(items))
    return ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)


def get_item_response(item_id="111", quantity=5, sold=2, price="44.90"):
    root = ElementTree.Element("GetItemResponse", xmlns=NS)
    ElementTree.SubElement(root, "Ack").text = "Success"
    item = ElementTree.SubElement(root, "Item")
    ElementTree.SubElement(item, "ItemID").text = item_id
    ElementTree.SubElement(item, "Quantity").text = str(quantity)
    selling = ElementTree.SubElement(item, "SellingStatus")
    ElementTree.SubElement(selling, "QuantitySold").text = str(sold)
    current = ElementTree.SubElement(selling, "CurrentPrice", currencyID="EUR")
    current.text = price
    return ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)


def get_item_admin_response(item_id="111", admin_ended=True, listing_status="Ended"):
    root = ElementTree.Element("GetItemResponse", xmlns=NS)
    ElementTree.SubElement(root, "Ack").text = "Success"
    item = ElementTree.SubElement(root, "Item")
    ElementTree.SubElement(item, "ItemID").text = item_id
    selling = ElementTree.SubElement(item, "SellingStatus")
    ElementTree.SubElement(selling, "AdminEnded").text = str(admin_ended).lower()
    ElementTree.SubElement(selling, "ListingStatus").text = listing_status
    violation = ElementTree.SubElement(item, "ItemPolicyViolation")
    ElementTree.SubElement(violation, "PolicyID").text = "12345"
    ElementTree.SubElement(violation, "PolicyText").text = "Product safety policy"
    return ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)


def admin_ended_list_response(item_id="444"):
    root = ElementTree.Element("GetSellerListResponse", xmlns=NS)
    ElementTree.SubElement(root, "Ack").text = "Success"
    items = ElementTree.SubElement(root, "ItemArray")
    item = ElementTree.SubElement(items, "Item")
    ElementTree.SubElement(item, "ItemID").text = item_id
    selling = ElementTree.SubElement(item, "SellingStatus")
    ElementTree.SubElement(selling, "AdminEnded").text = "true"
    violation = ElementTree.SubElement(item, "ItemPolicyViolation")
    ElementTree.SubElement(violation, "PolicyID").text = "9988"
    ElementTree.SubElement(violation, "PolicyText").text = "Pesticides policy"
    pagination = ElementTree.SubElement(root, "PaginationResult")
    ElementTree.SubElement(pagination, "TotalNumberOfPages").text = "1"
    return ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)


def selling_summary_response():
    root = ElementTree.Element("GetMyeBaySellingResponse", xmlns=NS)
    ElementTree.SubElement(root, "Ack").text = "Success"
    summary = ElementTree.SubElement(root, "Summary")
    ElementTree.SubElement(summary, "AmountLimitRemaining", currencyID="GBP").text = "7452.89"
    ElementTree.SubElement(summary, "QuantityLimitRemaining").text = "9174"
    return ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)


def updates(count):
    return [EbayListingUpdate(str(100 + index), 1, Decimal("12.34")) for index in range(count)]


def test_revise_inventory_sends_trading_headers_xml_and_chunks_by_four():
    session = FakeSession(
        [
            FakeResponse(response_xml(["100", "101", "102", "103"])),
            FakeResponse(response_xml(["104"])),
        ]
    )
    client = EbayClient(EbayConfig(site_id=3, access_token="token"), session=session)

    result = client.revise_inventory(updates(5))

    assert result.updated_count == 5
    assert result.calls == 2
    assert len(session.calls) == 2
    first_url, first_request = session.calls[0]
    assert first_url == "https://api.ebay.com/ws/api.dll"
    assert first_request["headers"]["X-EBAY-API-CALL-NAME"] == "ReviseInventoryStatus"
    assert first_request["headers"]["X-EBAY-API-SITEID"] == "3"
    assert first_request["headers"]["X-EBAY-API-IAF-TOKEN"] == "token"
    request_root = ElementTree.fromstring(first_request["data"])
    statuses = request_root.findall(f"{{{NS}}}InventoryStatus")
    assert len(statuses) == 4
    assert statuses[0].find(f"{{{NS}}}ItemID").text == "100"
    assert statuses[0].find(f"{{{NS}}}Quantity").text == "1"
    assert statuses[0].find(f"{{{NS}}}StartPrice").text == "12.34"


def test_revise_inventory_refreshes_oauth_token_once():
    session = FakeSession(
        [
            FakeResponse(json_data={"access_token": "fresh-token"}),
            FakeResponse(response_xml(["100"])),
        ]
    )
    config = EbayConfig(
        site_id=71,
        refresh_token="refresh",
        client_id="client",
        client_secret="secret",
    )

    EbayClient(config, session=session).revise_inventory(updates(1))

    token_url, token_request = session.calls[0]
    assert token_url.endswith("/identity/v1/oauth2/token")
    assert token_request["data"] == {"grant_type": "refresh_token", "refresh_token": "refresh"}
    assert session.calls[1][1]["headers"]["X-EBAY-API-IAF-TOKEN"] == "fresh-token"


def test_revise_inventory_raises_detailed_ebay_error():
    session = FakeSession([FakeResponse(response_xml([], ack="Failure", error="Listing is not active"))])
    client = EbayClient(EbayConfig(site_id=3, access_token="token"), session=session)

    with pytest.raises(EbayApiError, match="21916799: Listing is not active"):
        client.revise_inventory(updates(1))


def test_revise_inventory_accepts_warning_and_exposes_it():
    session = FakeSession([FakeResponse(response_xml(["100"], ack="Warning", error="Price unchanged"))])

    result = EbayClient(EbayConfig(site_id=3, access_token="token"), session=session).revise_inventory(updates(1))

    assert result.updated_item_ids == ["100"]
    assert result.warnings == ["21916799: Price unchanged"]


def test_revise_inventory_with_no_rows_does_not_call_api():
    session = FakeSession([])

    result = EbayClient(EbayConfig(site_id=3, access_token="token"), session=session).revise_inventory([])

    assert result.updated_count == 0
    assert result.calls == 0
    assert session.calls == []


def test_get_selling_summary_reads_official_remaining_monthly_limits():
    session = FakeSession([FakeResponse(selling_summary_response())])
    summary = EbayClient(EbayConfig(site_id=71, access_token="token"), session=session).get_selling_summary()

    assert summary.amount_limit_remaining == Decimal("7452.89")
    assert summary.currency == "GBP"
    assert summary.quantity_limit_remaining == 9174
    assert session.calls[0][1]["headers"]["X-EBAY-API-CALL-NAME"] == "GetMyeBaySelling"
    request = ElementTree.fromstring(session.calls[0][1]["data"])
    assert request.find(f"{{{NS}}}SellingSummary/{{{NS}}}Include").text == "true"
    assert request.find(f"{{{NS}}}ActiveList/{{{NS}}}Include").text == "false"


def test_revise_fixed_price_content_sends_new_primary_category():
    response = ElementTree.Element("ReviseFixedPriceItemResponse", xmlns=NS)
    ElementTree.SubElement(response, "Ack").text = "Success"
    session = FakeSession(
        [FakeResponse(ElementTree.tostring(response, encoding="utf-8", xml_declaration=True))]
    )
    client = EbayClient(EbayConfig(site_id=71, access_token="token"), session=session)

    client.revise_fixed_price_content(
        "398371707119",
        category_id="178984",
        title="Pulvérisateur VEVOR",
        description="Description",
        image_urls=("https://i.ebayimg.com/example.jpg",),
        aspects=(("Marque", "VEVOR"),),
        seller_policy_ids={
            "paymentPolicyId": "274181735012",
            "fulfillmentPolicyId": "274181755012",
            "returnPolicyId": "274181750012",
        },
    )

    request = ElementTree.fromstring(session.calls[0][1]["data"])
    item = request.find(f"{{{NS}}}Item")
    category = item.find(f"{{{NS}}}PrimaryCategory")
    assert category.find(f"{{{NS}}}CategoryID").text == "178984"
    profiles = item.find(f"{{{NS}}}SellerProfiles")
    assert profiles.find(
        f"{{{NS}}}SellerPaymentProfile/{{{NS}}}PaymentProfileID"
    ).text == "274181735012"
    assert profiles.find(
        f"{{{NS}}}SellerShippingProfile/{{{NS}}}ShippingProfileID"
    ).text == "274181755012"
    assert profiles.find(
        f"{{{NS}}}SellerReturnProfile/{{{NS}}}ReturnProfileID"
    ).text == "274181750012"
    assert session.calls[0][1]["headers"]["X-EBAY-API-CALL-NAME"] == "ReviseFixedPriceItem"


def test_end_listings_uses_batches_of_ten_and_reports_partial_failures():
    session = FakeSession([
        FakeResponse(end_items_response([str(value) for value in range(10)])),
        FakeResponse(end_items_response(["10"], ["11"])),
    ])
    client = EbayClient(EbayConfig(site_id=77, access_token="token"), session=session)

    result = client.end_listings([str(value) for value in range(12)], "OtherListingError")

    assert result.ended_item_ids == [str(value) for value in range(11)]
    assert result.ended_at == {
        str(value): "2026-09-03T08:00:00Z" for value in range(11)
    }
    assert result.errors == {"11": "17: Listing cannot be ended"}
    assert result.calls == 2
    first = ElementTree.fromstring(session.calls[0][1]["data"])
    assert len(first.findall(f"{{{NS}}}EndItemRequestContainer")) == 10
    assert session.calls[0][1]["headers"]["X-EBAY-API-CALL-NAME"] == "EndItems"


def test_revise_inventory_retries_once_with_forced_provider_token_after_401():
    session = FakeSession(
        [
            FakeResponse(status_code=401),
            FakeResponse(response_xml(["100"])),
        ]
    )
    forced = []

    def token_provider(force_refresh=False):
        forced.append(force_refresh)
        return "fresh-token" if force_refresh else "cached-token"

    client = EbayClient(EbayConfig(site_id=3), session=session, token_provider=token_provider)

    assert client.revise_inventory(updates(1)).updated_item_ids == ["100"]
    assert forced == [False, True]
    assert session.calls[0][1]["headers"]["X-EBAY-API-IAF-TOKEN"] == "cached-token"
    assert session.calls[1][1]["headers"]["X-EBAY-API-IAF-TOKEN"] == "fresh-token"


def test_get_active_listings_reads_all_pages_and_marketplaces():
    session = FakeSession([
        FakeResponse(active_listings_response([
            {
                "ItemID": "111", "SKU": "sku-de", "Site": "Germany",
                "Title": "German item", "QuantityAvailable": "3",
                "CurrentPrice": ("44.90", "EUR"), "ListingType": "FixedPriceItem",
                "PrimaryCategory": ("123", "Pumpen"),
            },
        ], page=1, total_pages=2)),
        FakeResponse(active_listings_response([
            {
                "ItemID": "222", "SKU": "sku-fr", "Site": "France",
                "Title": "French item", "QuantityAvailable": "0",
            },
        ], page=2, total_pages=2)),
    ])
    client = EbayClient(EbayConfig(site_id=71, access_token="token"), session=session)

    listings = client.get_active_listings(entries_per_page=100)

    assert [(value.item_id, value.marketplace_id) for value in listings] == [
        ("111", "EBAY_DE"), ("222", "EBAY_FR"),
    ]
    assert listings[0].quantity_available == 3
    assert listings[0].current_price == Decimal("44.90")
    assert listings[0].currency == "EUR"
    assert listings[0].listing_format == "FIXED_PRICE"
    assert listings[0].category_id == "123"
    assert len(session.calls) == 2
    first_request = ElementTree.fromstring(session.calls[0][1]["data"])
    assert first_request.find(
        f"{{{NS}}}Pagination/{{{NS}}}EntriesPerPage"
    ).text == "100"
    assert first_request.find(f"{{{NS}}}EndTimeFrom") is not None
    assert session.calls[0][1]["headers"]["X-EBAY-API-CALL-NAME"] == "GetSellerList"
    selectors = [node.text for node in first_request.findall(f"{{{NS}}}OutputSelector")]
    assert "ItemArray.Item.Quantity" in selectors
    assert "ItemArray.Item.SellingStatus.QuantitySold" in selectors
    second_request = ElementTree.fromstring(session.calls[1][1]["data"])
    assert second_request.find(
        f"{{{NS}}}Pagination/{{{NS}}}PageNumber"
    ).text == "2"


def test_get_active_listing_contents_reads_detailed_content_in_bounded_pages():
    payload = ElementTree.fromstring(active_listings_response([{
        "ItemID": "111", "SKU": "sku-de", "Site": "Germany",
        "Title": "German item", "Description": "<p>Detailed HTML</p>",
        "PrimaryCategory": ("123", "Pumpen"),
        "PictureURLs": ("https://i.ebayimg.com/image.jpg",),
    }]))
    item = payload.find(f".//{{{NS}}}Item")
    specifics = ElementTree.SubElement(item, f"{{{NS}}}ItemSpecifics")
    name_value = ElementTree.SubElement(specifics, f"{{{NS}}}NameValueList")
    ElementTree.SubElement(name_value, f"{{{NS}}}Name").text = "Brand"
    ElementTree.SubElement(name_value, f"{{{NS}}}Value").text = "VEVOR"
    client = EbayClient(
        EbayConfig(site_id=71, access_token="token"),
        session=FakeSession([FakeResponse(ElementTree.tostring(payload, encoding="utf-8"))]),
    )

    contents = client.get_active_listing_contents(entries_per_page=25)

    assert len(contents) == 1
    assert contents[0].item_id == "111"
    assert contents[0].marketplace_id == "EBAY_DE"
    assert contents[0].description_html == "<p>Detailed HTML</p>"
    assert contents[0].description_text == "Detailed HTML"
    assert contents[0].aspects == (("Brand", "VEVOR"),)
    request = ElementTree.fromstring(client.session.calls[0][1]["data"])
    assert request.find(f"{{{NS}}}Pagination/{{{NS}}}EntriesPerPage").text == "25"
    selectors = [node.text for node in request.findall(f"{{{NS}}}OutputSelector")]
    assert "ItemArray.Item.Description" in selectors
    assert "ItemArray.Item.ItemSpecifics.NameValueList.Name" in selectors
    assert "ItemArray.Item.ItemSpecifics.NameValueList.Value" in selectors


def test_get_my_ebay_active_listings_matches_seller_hub_and_reads_routing_marketplace():
    session = FakeSession([
        FakeResponse(my_ebay_active_response([
            {
                "ItemID": "111", "SKU": "w3-1-ebay-de-source-hash",
                "Title": "German item", "Quantity": "1",
                "CurrentPrice": ("44.90", "EUR"),
                "ListingType": "FixedPriceItem",
            },
            {
                "ItemID": "222", "SKU": "W3I-ABCDEFGHIJKLMNOP",
                "Title": "Canonical item", "Quantity": "1",
            },
        ])),
    ])
    client = EbayClient(EbayConfig(site_id=71, access_token="token"), session=session)

    listings = client.get_my_ebay_active_listings()

    assert [(value.item_id, value.marketplace_id) for value in listings] == [
        ("111", "EBAY_DE"), ("222", "EBAY_UNKNOWN"),
    ]
    assert listings[0].quantity_available == 1
    assert session.calls[0][1]["headers"]["X-EBAY-API-CALL-NAME"] == "GetMyeBaySelling"
    request = ElementTree.fromstring(session.calls[0][1]["data"])
    assert request.find(f"{{{NS}}}IncludeNotes").text == "true"
    assert request.find(f"{{{NS}}}ActiveList/{{{NS}}}Include").text == "true"


def test_get_my_ebay_active_listings_keeps_administrative_fields():
    payload = ElementTree.fromstring(my_ebay_active_response([{"ItemID": "123", "Title": "Held", "Quantity": "1"}]))
    item = payload.find(f".//{{{NS}}}Item")
    selling = item.find(f"{{{NS}}}SellingStatus")
    if selling is None:
        selling = ElementTree.SubElement(item, f"{{{NS}}}SellingStatus")
    ElementTree.SubElement(selling, f"{{{NS}}}ListingStatus").text = "Active"
    ElementTree.SubElement(selling, f"{{{NS}}}ListingOnHold").text = "true"
    ElementTree.SubElement(selling, f"{{{NS}}}AdminEnded").text = "false"
    violation = ElementTree.SubElement(item, f"{{{NS}}}ItemPolicyViolation")
    ElementTree.SubElement(violation, f"{{{NS}}}PolicyID").text = "P1"
    ElementTree.SubElement(violation, f"{{{NS}}}PolicyText").text = "Product safety"
    client = EbayClient(
        EbayConfig(site_id=71, access_token="token"),
        session=FakeSession([FakeResponse(ElementTree.tostring(payload, encoding="utf-8"))]),
    )
    listing = client.get_my_ebay_active_listings()[0]
    assert listing.listing_status == "Active"
    assert listing.listing_on_hold is True
    assert listing.admin_ended is False
    assert (listing.policy_id, listing.policy_text) == ("P1", "Product safety")


def test_get_active_listings_derives_zero_stock_in_the_same_bulk_call():
    session = FakeSession(
        [
            FakeResponse(
                active_listings_response(
                    [
                        {
                            "ItemID": "396905909440",
                            "Site": "Germany",
                            "Title": "Out of stock item",
                            "Quantity": "1",
                            "QuantitySold": "1",
                        }
                    ]
                )
            )
        ]
    )
    client = EbayClient(EbayConfig(site_id=77, access_token="token"), session=session)

    listings = client.get_active_listings()

    assert listings[0].quantity_available == 0
    assert len(session.calls) == 1


def test_get_active_listings_prefers_explicit_available_quantity():
    session = FakeSession(
        [
            FakeResponse(
                active_listings_response(
                    [
                        {
                            "ItemID": "111",
                            "QuantityAvailable": "2",
                            "Quantity": "10",
                            "QuantitySold": "9",
                        }
                    ]
                )
            )
        ]
    )

    listing = EbayClient(
        EbayConfig(site_id=71, access_token="token"), session=session
    ).get_active_listings()[0]

    assert listing.quantity_available == 2


def test_get_active_listings_maps_ebay_motors_to_the_us_marketplace():
    session = FakeSession(
        [
            FakeResponse(
                active_listings_response(
                    [{"ItemID": "396640645508", "Site": "eBayMotors"}]
                )
            )
        ]
    )

    listing = EbayClient(
        EbayConfig(site_id=100, access_token="token"), session=session
    ).get_active_listings()[0]

    assert listing.marketplace_id == "EBAY_US"


def test_get_active_listings_maps_australia_marketplace():
    session = FakeSession(
        [
            FakeResponse(
                active_listings_response(
                    [{"ItemID": "396717473124", "Site": "Australia"}]
                )
            )
        ]
    )

    listing = EbayClient(
        EbayConfig(site_id=15, access_token="token"), session=session
    ).get_active_listings()[0]

    assert listing.marketplace_id == "EBAY_AU"


def test_get_active_listings_reads_first_picture_without_an_extra_call():
    session = FakeSession(
        [
            FakeResponse(
                active_listings_response(
                    [
                        {
                            "ItemID": "111",
                            "PictureURLs": [
                                "https://i.ebayimg.com/images/g/first/s-l1600.jpg",
                                "https://i.ebayimg.com/images/g/second/s-l1600.jpg",
                            ],
                        }
                    ]
                )
            )
        ]
    )

    listing = EbayClient(
        EbayConfig(site_id=71, access_token="token"), session=session
    ).get_active_listings()[0]

    assert listing.image_url == "https://i.ebayimg.com/images/g/first/s-l1600.jpg"
    assert len(session.calls) == 1
    request = ElementTree.fromstring(session.calls[0][1]["data"])
    selectors = [node.text for node in request.findall(f"{{{NS}}}OutputSelector")]
    assert "ItemArray.Item.PictureDetails.PictureURL" in selectors


def test_get_listing_reads_one_item_and_computes_available_quantity():
    session = FakeSession([FakeResponse(get_item_response())])
    client = EbayClient(EbayConfig(site_id=71, access_token="token"), session=session)

    snapshot = client.get_listing("111")

    assert snapshot.item_id == "111"
    assert snapshot.quantity_available == 3
    assert snapshot.current_price == Decimal("44.90")
    assert snapshot.currency == "EUR"
    assert session.calls[0][1]["headers"]["X-EBAY-API-CALL-NAME"] == "GetItem"
    request = ElementTree.fromstring(session.calls[0][1]["data"])
    assert request.find(f"{{{NS}}}ItemID").text == "111"


def test_get_listing_administrative_status_detects_ebay_policy_removal():
    session = FakeSession([FakeResponse(get_item_admin_response())])
    client = EbayClient(EbayConfig(site_id=77, access_token="token"), session=session)

    status = client.get_listing_administrative_status("111")

    assert status.admin_ended is True
    assert status.listing_status == "Ended"
    assert status.policy_id == "12345"
    assert status.policy_text == "Product safety policy"
    request = ElementTree.fromstring(session.calls[0][1]["data"])
    selectors = [node.text for node in request.findall(f"{{{NS}}}OutputSelector")]
    assert "Item.SellingStatus.AdminEnded" in selectors



def test_get_listing_administrative_status_accepts_policy_failure_21920397():
    root = ElementTree.Element("GetItemResponse", xmlns=NS)
    ElementTree.SubElement(root, "Ack").text = "Failure"

    error = ElementTree.SubElement(root, "Errors")
    ElementTree.SubElement(error, "ErrorCode").text = "21920397"
    ElementTree.SubElement(error, "LongMessage").text = (
        "Cette annonce a ete supprimee pour non-conformite."
    )

    item = ElementTree.SubElement(root, "Item")
    ElementTree.SubElement(item, "ItemID").text = "398362571020"
    selling = ElementTree.SubElement(item, "SellingStatus")
    ElementTree.SubElement(selling, "ListingStatus").text = "Completed"

    session = FakeSession([
        FakeResponse(
            ElementTree.tostring(
                root, encoding="utf-8", xml_declaration=True
            )
        )
    ])
    client = EbayClient(
        EbayConfig(site_id=77, access_token="token"),
        session=session,
    )

    status = client.get_listing_administrative_status("398362571020")

    assert status.item_id == "398362571020"
    assert status.admin_ended is True
    assert status.listing_status == "Completed"
    assert status.policy_error_code == "21920397"
    assert "non-conformite" in status.policy_text

def test_get_administratively_ended_listings_uses_one_bulk_seller_call():
    session = FakeSession([FakeResponse(admin_ended_list_response())])
    client = EbayClient(EbayConfig(site_id=77, access_token="token"), session=session)

    statuses = client.get_administratively_ended_listings()

    assert [(status.item_id, status.policy_id) for status in statuses] == [("444", "9988")]
    request = ElementTree.fromstring(session.calls[0][1]["data"])
    assert request.find(f"{{{NS}}}AdminEndedItemsOnly").text == "true"
    selectors = [node.text for node in request.findall(f"{{{NS}}}OutputSelector")]
    assert "ItemArray.Item.Title" in selectors
    assert "ItemArray.Item.Site" in selectors
    assert session.calls[0][1]["headers"]["X-EBAY-API-CALL-NAME"] == "GetSellerList"
