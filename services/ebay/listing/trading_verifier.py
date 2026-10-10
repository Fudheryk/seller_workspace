from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from xml.etree import ElementTree

import requests

from projects.seller_workspace.services.ebay.client import EbayApiError, XML_NAMESPACE
from projects.seller_workspace.services.ebay.config import EbayConfig
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing.seller_config import SellerMarketplaceConfig


@dataclass(frozen=True)
class TradingVerificationResult:
    acknowledgement: str
    item_id: str
    fees: tuple[dict[str, str], ...]
    warnings: tuple[str, ...]

    def to_dict(self) -> dict:
        return {"acknowledgement": self.acknowledgement, "item_id": self.item_id,
                "fees": list(self.fees), "warnings": list(self.warnings),
                "listing_created": False}


class TradingListingVerifier:
    def __init__(self, config: EbayConfig, token_provider, *, session=None):
        self.config = config
        self.token_provider = token_provider
        self.session = session or requests.Session()

    def verify(self, request_xml: bytes) -> TradingVerificationResult:
        response = None
        for force_refresh in (False, True):
            token = self.token_provider(force_refresh=force_refresh)
            try:
                response = self.session.post(
                    self.config.api_url,
                    headers={"Content-Type": "text/xml",
                             "X-EBAY-API-CALL-NAME": "VerifyAddFixedPriceItem",
                             "X-EBAY-API-COMPATIBILITY-LEVEL": self.config.compatibility_level,
                             "X-EBAY-API-SITEID": str(self.config.site_id),
                             "X-EBAY-API-IAF-TOKEN": token},
                    data=request_xml, timeout=self.config.timeout,
                )
            except requests.RequestException as exc:
                raise EbayApiError("Unable to call eBay Trading VerifyAddFixedPriceItem") from exc
            if response.status_code != 401 or force_refresh:
                break
        if response is None or not 200 <= response.status_code < 300:
            status = response.status_code if response is not None else "unknown"
            raise EbayApiError(f"eBay Trading VerifyAddFixedPriceItem failed with HTTP {status}")
        try:
            root = ElementTree.fromstring(response.content)
        except ElementTree.ParseError as exc:
            raise EbayApiError("eBay Trading verification returned invalid XML") from exc
        ack = _text(root, "Ack")
        errors = tuple(_errors(root))
        if ack not in {"Success", "Warning"}:
            raise EbayApiError("; ".join(errors) or f"eBay Trading verification returned Ack={ack or 'missing'}")
        fees = []
        for fee in root.findall(f".//{{{XML_NAMESPACE}}}Fees/{{{XML_NAMESPACE}}}Fee"):
            amount = fee.find(f"{{{XML_NAMESPACE}}}Fee")
            fees.append({"name": _text(fee, "Name"), "value": (amount.text or "").strip() if amount is not None else "",
                         "currency": amount.attrib.get("currencyID", "") if amount is not None else ""})
        return TradingVerificationResult(ack, _text(root, "ItemID"), tuple(fees), errors)


def build_verify_fixed_price_xml(*, sku: str, marketplace_id: str,
                                 preparation, seller_config: SellerMarketplaceConfig,
                                 location: dict, quantity: int = 1) -> bytes:
    if quantity <= 0:
        raise ListingContractError("Trading verification quantity must be greater than zero")
    error_language = {
        "EBAY_FR": "fr_FR",
        "EBAY_GB": "en_GB",
        "EBAY_DE": "de_DE",
        "EBAY_US": "en_US",
    }.get(marketplace_id)
    if error_language is None:
        raise ListingContractError(f"Trading verification does not support {marketplace_id}")
    normalized_sku = str(sku or "").strip()
    if not normalized_sku:
        raise ListingContractError("Trading verification requires the canonical SKU")
    payload = preparation.payload
    product = payload.get("product", {})
    address = location.get("location", {}).get("address", {})
    country = str(address.get("country") or "").upper()
    city = str(address.get("city") or address.get("stateOrProvince") or "").strip()
    postal_code = str(address.get("postalCode") or "").strip()
    if len(country) != 2 or not city or not postal_code:
        raise ListingContractError(
            "configured Inventory Location must expose country, city and postalCode"
        )
    price = payload.get("pricingSummary", {}).get("price", {})
    currency = str(price.get("currency") or "")
    amount = str(price.get("value") or "")
    try:
        if Decimal(amount) <= 0:
            raise ValueError
    except Exception as exc:
        raise ListingContractError("prepared listing price is invalid") from exc
    condition_id = {"NEW": "1000"}.get(str(payload.get("condition") or "").upper())
    if not condition_id:
        raise ListingContractError("Trading verification currently supports condition NEW only")

    root = ElementTree.Element("VerifyAddFixedPriceItemRequest", xmlns=XML_NAMESPACE)
    ElementTree.SubElement(root, "ErrorLanguage").text = error_language
    ElementTree.SubElement(root, "WarningLevel").text = "High"
    item = ElementTree.SubElement(root, "Item")
    ElementTree.SubElement(item, "Title").text = str(product.get("title") or "")
    ElementTree.SubElement(item, "Description").text = str(product.get("description") or "")
    category = ElementTree.SubElement(item, "PrimaryCategory")
    ElementTree.SubElement(category, "CategoryID").text = str(payload.get("categoryId") or "")
    start_price = ElementTree.SubElement(item, "StartPrice", currencyID=currency)
    start_price.text = amount
    ElementTree.SubElement(item, "CategoryMappingAllowed").text = "true"
    ElementTree.SubElement(item, "ConditionID").text = condition_id
    ElementTree.SubElement(item, "Country").text = country
    ElementTree.SubElement(item, "Currency").text = currency
    ElementTree.SubElement(item, "ListingDuration").text = "GTC"
    ElementTree.SubElement(item, "ListingType").text = "FixedPriceItem"
    ElementTree.SubElement(item, "Location").text = city
    ElementTree.SubElement(item, "PostalCode").text = postal_code
    pictures = ElementTree.SubElement(item, "PictureDetails")
    for image_url in product.get("imageUrls", []):
        ElementTree.SubElement(pictures, "PictureURL").text = str(image_url)
    ElementTree.SubElement(item, "Quantity").text = str(quantity)
    ElementTree.SubElement(item, "SKU").text = normalized_sku
    specifics = ElementTree.SubElement(item, "ItemSpecifics")
    for aspect in product.get("aspects", []):
        if not isinstance(aspect, dict):
            continue
        values = aspect.get("values")
        if not isinstance(values, list) or not values:
            continue
        entry = ElementTree.SubElement(specifics, "NameValueList")
        ElementTree.SubElement(entry, "Name").text = str(aspect.get("name") or "")
        for value in values:
            ElementTree.SubElement(entry, "Value").text = str(value)
    profiles = ElementTree.SubElement(item, "SellerProfiles")
    for tag, id_tag, profile_id in (
        ("SellerPaymentProfile", "PaymentProfileID", seller_config.payment_policy_id),
        ("SellerReturnProfile", "ReturnProfileID", seller_config.return_policy_id),
        ("SellerShippingProfile", "ShippingProfileID", seller_config.fulfillment_policy_id),
    ):
        profile = ElementTree.SubElement(profiles, tag)
        ElementTree.SubElement(profile, id_tag).text = profile_id
    return ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)


def _text(root, name: str) -> str:
    node = root.find(f"{{{XML_NAMESPACE}}}{name}")
    return (node.text or "").strip() if node is not None else ""


def _errors(root):
    for error in root.findall(f"{{{XML_NAMESPACE}}}Errors"):
        code = _text(error, "ErrorCode")
        message = _text(error, "LongMessage") or _text(error, "ShortMessage") or "Unknown eBay error"
        yield f"{code}: {message}" if code else message
