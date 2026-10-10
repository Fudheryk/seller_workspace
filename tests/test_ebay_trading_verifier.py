from types import SimpleNamespace
from xml.etree import ElementTree

from projects.seller_workspace.services.ebay.client import XML_NAMESPACE
from projects.seller_workspace.services.ebay.config import EbayConfig
from projects.seller_workspace.services.ebay.listing.seller_config import SellerMarketplaceConfig
from projects.seller_workspace.services.ebay.listing.trading_verifier import TradingListingVerifier, build_verify_fixed_price_xml


class Response:
    status_code = 200
    content = b"""<?xml version='1.0'?>
    <VerifyAddFixedPriceItemResponse xmlns='urn:ebay:apis:eBLBaseComponents'>
      <Ack>Success</Ack><ItemID>0</ItemID><Fees><Fee><Name>InsertionFee</Name>
      <Fee currencyID='EUR'>0.00</Fee></Fee></Fees>
    </VerifyAddFixedPriceItemResponse>"""


class Session:
    def __init__(self):
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return Response()


def preparation():
    return SimpleNamespace(payload={
        "categoryId": "16081", "condition": "NEW",
        "pricingSummary": {"price": {"currency": "EUR", "value": "57.78"}},
        "product": {"title": "Eastpak backpack", "description": "A backpack",
                    "imageUrls": ["https://img.example/one.jpg"],
                    "aspects": [{"name": "Marque", "values": ["EASTPAK"]}]},
    })


def seller():
    return SellerMarketplaceConfig(1, "EBAY_FR", "pay", "ship", "return", "main", True)


def test_builds_trading_verification_from_reviewed_payload_and_business_profiles():
    xml = build_verify_fixed_price_xml(
        sku="W3I-ABCDEFGHIJKLMNOP", marketplace_id="EBAY_FR",
        preparation=preparation(), seller_config=seller(),
        location={"location": {"address": {
            "country": "FR", "city": "Paris", "postalCode": "75001"
        }}}, quantity=1,
    )
    root = ElementTree.fromstring(xml)
    ns = {"e": XML_NAMESPACE}
    assert root.findtext("e:Item/e:PrimaryCategory/e:CategoryID", namespaces=ns) == "16081"
    assert root.findtext("e:Item/e:SellerProfiles/e:SellerPaymentProfile/e:PaymentProfileID", namespaces=ns) == "pay"
    assert root.findtext("e:Item/e:SellerProfiles/e:SellerReturnProfile/e:ReturnProfileID", namespaces=ns) == "return"
    assert root.findtext("e:Item/e:SellerProfiles/e:SellerShippingProfile/e:ShippingProfileID", namespaces=ns) == "ship"
    assert root.findtext("e:Item/e:Quantity", namespaces=ns) == "1"
    assert root.findtext("e:Item/e:PostalCode", namespaces=ns) == "75001"


def test_verify_call_never_adds_a_listing_and_returns_fee_estimate():
    session = Session()
    verifier = TradingListingVerifier(
        EbayConfig(site_id=71, api_url="https://api.example/ws/api.dll"),
        lambda force_refresh=False: "token", session=session,
    )
    result = verifier.verify(b"<request/>")
    assert result.item_id == "0"
    assert result.fees == ({"name": "InsertionFee", "value": "0.00", "currency": "EUR"},)
    assert session.calls[0][1]["headers"]["X-EBAY-API-CALL-NAME"] == "VerifyAddFixedPriceItem"
