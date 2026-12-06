import base64
import html
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Iterable
from xml.etree import ElementTree

import requests

from projects.seller_workspace.services.ebay.config import EbayConfig

XML_NAMESPACE = "urn:ebay:apis:eBLBaseComponents"
MAX_UPDATES_PER_CALL = 4


class EbayConfigurationError(RuntimeError):
    pass


class EbayApiError(RuntimeError):
    pass


@dataclass(frozen=True)
class EbayListingUpdate:
    item_id: str
    quantity: int
    price: Decimal


@dataclass(frozen=True)
class EbaySellerListing:
    item_id: str
    sku: str
    marketplace_id: str
    title: str
    quantity_available: int | None
    current_price: Decimal | None = None
    currency: str = ""
    listing_format: str = ""
    category_id: str = ""
    category_name: str = ""
    image_url: str = ""
    listing_status: str = ""
    listing_on_hold: bool = False
    admin_ended: bool = False
    policy_id: str = ""
    policy_text: str = ""
    start_time: str = ""


@dataclass(frozen=True)
class EbayListingContent:
    item_id: str
    title: str
    description_html: str
    description_text: str
    category_id: str
    category_name: str
    sku: str
    images: tuple[str, ...]
    aspects: tuple[tuple[str, str], ...]
    payment_policy_id: str = ""
    fulfillment_policy_id: str = ""
    return_policy_id: str = ""
    start_time: str = ""
    marketplace_id: str = ""


@dataclass(frozen=True)
class EbayListingSnapshot:
    item_id: str
    quantity_available: int
    current_price: Decimal
    currency: str


@dataclass(frozen=True)
class EbayListingAdministrativeStatus:
    item_id: str
    admin_ended: bool
    listing_status: str
    listing_on_hold: bool = False
    policy_id: str = ""
    policy_text: str = ""
    title: str = ""
    sku: str = ""
    marketplace_id: str = ""
    image_url: str = ""
    policy_error_code: str = ""


@dataclass(frozen=True)
class EbaySellingSummary:
    amount_limit_remaining: Decimal | None
    currency: str
    quantity_limit_remaining: int | None


@dataclass
class EbayUpdateResult:
    updated_item_ids: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    calls: int = 0
    errors: dict[str, str] = field(default_factory=dict)

    @property
    def updated_count(self) -> int:
        return len(self.updated_item_ids)


@dataclass
class EbayEndListingsResult:
    ended_item_ids: list[str] = field(default_factory=list)
    ended_at: dict[str, str] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)
    calls: int = 0


def _chunks(values: list[EbayListingUpdate], size: int) -> Iterable[list[EbayListingUpdate]]:
    for index in range(0, len(values), size):
        yield values[index : index + size]


def _node_text(root, name: str) -> str:
    node = root.find(f"{{{XML_NAMESPACE}}}{name}")
    return (node.text or "").strip() if node is not None else ""


def _error_messages(root) -> list[str]:
    messages = []
    for error in root.findall(f"{{{XML_NAMESPACE}}}Errors"):
        code = _node_text(error, "ErrorCode")
        short = _node_text(error, "ShortMessage")
        long_message = _node_text(error, "LongMessage")
        detail = long_message or short or "Unknown eBay error"
        messages.append(f"{code}: {detail}" if code else detail)
    return messages


class EbayClient:
    def __init__(self, config: EbayConfig, session=None, token_provider=None):
        self.config = config
        self.session = session or requests.Session()
        self.token_provider = token_provider
        self._access_token = config.access_token

    def _refresh_access_token(self, force_refresh: bool = False) -> str:
        if self.token_provider:
            token = self.token_provider(force_refresh=force_refresh)
            self._access_token = token
            return token
        if not (self.config.refresh_token and self.config.client_id and self.config.client_secret):
            raise EbayConfigurationError(
                "Configure EBAY_ACCESS_TOKEN, or EBAY_CLIENT_ID/EBAY_CLIENT_SECRET/EBAY_REFRESH_TOKEN"
            )
        credentials = f"{self.config.client_id}:{self.config.client_secret}".encode("utf-8")
        try:
            response = self.session.post(
                self.config.token_url,
                headers={
                    "Authorization": f"Basic {base64.b64encode(credentials).decode('ascii')}",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
                data={"grant_type": "refresh_token", "refresh_token": self.config.refresh_token},
                timeout=self.config.timeout,
            )
            response.raise_for_status()
            token = response.json()["access_token"]
        except (requests.RequestException, KeyError, ValueError) as exc:
            raise EbayApiError(f"Unable to refresh the eBay access token: {exc}") from exc
        self._access_token = token
        return token

    def _get_access_token(self, force_refresh: bool = False) -> str:
        if force_refresh:
            return self._refresh_access_token(force_refresh=True)
        return self._access_token or self._refresh_access_token()

    @staticmethod
    def _build_request(updates: list[EbayListingUpdate]) -> bytes:
        root = ElementTree.Element("ReviseInventoryStatusRequest", xmlns=XML_NAMESPACE)
        for update in updates:
            status = ElementTree.SubElement(root, "InventoryStatus")
            ElementTree.SubElement(status, "ItemID").text = str(update.item_id)
            ElementTree.SubElement(status, "Quantity").text = str(int(update.quantity))
            ElementTree.SubElement(status, "StartPrice").text = format(update.price, "f")
        return ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)

    def _revise_batch(self, updates: list[EbayListingUpdate]) -> tuple[list[str], list[str]]:
        request_body = self._build_request(updates)

        def send(access_token: str):
            return self.session.post(
                self.config.api_url,
                headers={
                    "Content-Type": "text/xml",
                    "X-EBAY-API-CALL-NAME": "ReviseInventoryStatus",
                    "X-EBAY-API-COMPATIBILITY-LEVEL": self.config.compatibility_level,
                    "X-EBAY-API-SITEID": str(self.config.site_id),
                    "X-EBAY-API-IAF-TOKEN": access_token,
                },
                data=request_body,
                timeout=self.config.timeout,
            )

        try:
            response = send(self._get_access_token())
            if response.status_code == 401 and (self.token_provider or self.config.refresh_token):
                response = send(self._get_access_token(force_refresh=True))
            response.raise_for_status()
            root = ElementTree.fromstring(response.content)
        except (requests.RequestException, ElementTree.ParseError) as exc:
            raise EbayApiError(f"Invalid response from eBay: {exc}") from exc

        ack = _node_text(root, "Ack")
        messages = _error_messages(root)
        if ack not in {"Success", "Warning"}:
            raise EbayApiError("; ".join(messages) or f"eBay returned Ack={ack or 'missing'}")
        item_ids = [_node_text(status, "ItemID") for status in root.findall(f"{{{XML_NAMESPACE}}}InventoryStatus")]
        return [item_id for item_id in item_ids if item_id], messages

    def revise_inventory(self, updates: Iterable[EbayListingUpdate]) -> EbayUpdateResult:
        values = list(updates)
        result = EbayUpdateResult()
        for batch in _chunks(values, MAX_UPDATES_PER_CALL):
            item_ids, warnings = self._revise_batch(batch)
            result.updated_item_ids.extend(item_ids)
            result.warnings.extend(warnings)
            result.calls += 1
        return result

    def set_listing_sku_for_inventory_migration(self, item_id: str, sku: str) -> None:
        """Set the missing Custom Label required by Inventory migration.

        This narrowly scoped Trading call is a one-time migration bridge. It
        does not revise price, quantity or listing content and must not be used
        by the recurring synchronization path.
        """

        normalized_item_id = str(item_id or "").strip()
        normalized_sku = str(sku or "").strip()
        if not normalized_item_id.isdigit() or not normalized_sku:
            raise EbayConfigurationError("numeric Item ID and non-empty SKU are required")
        root = ElementTree.Element("ReviseFixedPriceItemRequest", xmlns=XML_NAMESPACE)
        item = ElementTree.SubElement(root, "Item")
        ElementTree.SubElement(item, "ItemID").text = normalized_item_id
        ElementTree.SubElement(item, "SKU").text = normalized_sku
        response = self._call_trading(
            "ReviseFixedPriceItem",
            ElementTree.tostring(root, encoding="utf-8", xml_declaration=True),
        )
        ack = _node_text(response, "Ack")
        if ack not in {"Success", "Warning"}:
            raise EbayApiError(
                "; ".join(_error_messages(response))
                or f"eBay returned Ack={ack or 'missing'} while setting listing SKU"
            )

    def set_listing_policies_for_inventory_migration(
        self,
        item_id: str,
        *,
        payment_policy_id: str,
        fulfillment_policy_id: str,
        return_policy_id: str,
    ) -> None:
        """Attach configured Business Policies as a one-time migration bridge."""

        normalized_item_id = str(item_id or "").strip()
        policy_ids = tuple(
            str(value or "").strip()
            for value in (payment_policy_id, fulfillment_policy_id, return_policy_id)
        )
        if not normalized_item_id.isdigit() or any(not value for value in policy_ids):
            raise EbayConfigurationError("Item ID and all Business Policy IDs are required")
        root = ElementTree.Element("ReviseFixedPriceItemRequest", xmlns=XML_NAMESPACE)
        item = ElementTree.SubElement(root, "Item")
        ElementTree.SubElement(item, "ItemID").text = normalized_item_id
        profiles = ElementTree.SubElement(item, "SellerProfiles")
        for container_name, field_name, value in (
            ("SellerPaymentProfile", "PaymentProfileID", policy_ids[0]),
            ("SellerShippingProfile", "ShippingProfileID", policy_ids[1]),
            ("SellerReturnProfile", "ReturnProfileID", policy_ids[2]),
        ):
            container = ElementTree.SubElement(profiles, container_name)
            ElementTree.SubElement(container, field_name).text = value
        response = self._call_trading(
            "ReviseFixedPriceItem",
            ElementTree.tostring(root, encoding="utf-8", xml_declaration=True),
        )
        ack = _node_text(response, "Ack")
        if ack not in {"Success", "Warning"}:
            raise EbayApiError(
                "; ".join(_error_messages(response))
                or f"eBay returned Ack={ack or 'missing'} while setting Business Policies"
            )

    def end_listings(self, item_ids: Iterable[str], reason: str) -> EbayEndListingsResult:
        """End active Trading listings in eBay-supported batches of ten."""

        allowed_reasons = {"Incorrect", "LostOrBroken", "NotAvailable", "OtherListingError"}
        if reason not in allowed_reasons:
            raise EbayConfigurationError("unsupported eBay listing ending reason")
        values = list(dict.fromkeys(str(value).strip() for value in item_ids))
        if not values or any(not value.isdigit() for value in values):
            raise EbayConfigurationError("numeric eBay Item IDs are required")
        result = EbayEndListingsResult()
        for offset in range(0, len(values), 10):
            batch = values[offset : offset + 10]
            root = ElementTree.Element("EndItemsRequest", xmlns=XML_NAMESPACE)
            for item_id in batch:
                container = ElementTree.SubElement(root, "EndItemRequestContainer")
                ElementTree.SubElement(container, "MessageID").text = item_id
                ElementTree.SubElement(container, "ItemID").text = item_id
                ElementTree.SubElement(container, "EndingReason").text = reason
            response = self._call_trading(
                "EndItems",
                ElementTree.tostring(root, encoding="utf-8", xml_declaration=True),
            )
            returned = set()
            for container in response.findall(f"{{{XML_NAMESPACE}}}EndItemResponseContainer"):
                item_id = _child_text(container, "CorrelationID")
                if not item_id:
                    continue
                returned.add(item_id)
                errors = _error_messages(container)
                if errors:
                    result.errors[item_id] = "; ".join(errors)
                elif _child_text(container, "EndTime"):
                    result.ended_item_ids.append(item_id)
                    result.ended_at[item_id] = _child_text(container, "EndTime")
                else:
                    result.errors[item_id] = "eBay did not confirm the listing end"
            for item_id in set(batch) - returned:
                result.errors[item_id] = "; ".join(_error_messages(response)) or "missing eBay response"
            result.calls += 1
        return result

    def get_active_listings(self, *, entries_per_page: int = 200) -> tuple[EbaySellerListing, ...]:
        """Read active listings in bulk, including their actual listing marketplace."""

        if entries_per_page < 1 or entries_per_page > 200:
            raise EbayConfigurationError("active listing page size must be between 1 and 200")
        page_number = 1
        total_pages = 1
        listings = []
        while page_number <= total_pages:
            now = datetime.now(timezone.utc)
            root = ElementTree.Element("GetSellerListRequest", xmlns=XML_NAMESPACE)
            ElementTree.SubElement(root, "DetailLevel").text = "ReturnAll"
            ElementTree.SubElement(root, "GranularityLevel").text = "Coarse"
            for selector in (
                "ItemArray.Item.ItemID",
                "ItemArray.Item.SKU",
                "ItemArray.Item.Site",
                "ItemArray.Item.Title",
                "ItemArray.Item.QuantityAvailable",
                "ItemArray.Item.Quantity",
                "ItemArray.Item.SellingStatus.QuantitySold",
                "ItemArray.Item.SellingStatus.CurrentPrice",
                "ItemArray.Item.ListingType",
                "ItemArray.Item.ListingDetails.StartTime",
                "ItemArray.Item.PrimaryCategory.CategoryID",
                "ItemArray.Item.PrimaryCategory.CategoryName",
                "ItemArray.Item.PictureDetails.GalleryURL",
                "ItemArray.Item.PictureDetails.PictureURL",
                "PaginationResult",
            ):
                ElementTree.SubElement(root, "OutputSelector").text = selector
            ElementTree.SubElement(root, "EndTimeFrom").text = _ebay_time(now)
            ElementTree.SubElement(root, "EndTimeTo").text = _ebay_time(
                now + timedelta(days=120)
            )
            pagination = ElementTree.SubElement(root, "Pagination")
            ElementTree.SubElement(pagination, "EntriesPerPage").text = str(entries_per_page)
            ElementTree.SubElement(pagination, "PageNumber").text = str(page_number)
            response_root = self._call_trading(
                "GetSellerList",
                ElementTree.tostring(root, encoding="utf-8", xml_declaration=True),
            )
            ack = _node_text(response_root, "Ack")
            if ack not in {"Success", "Warning"}:
                raise EbayApiError(
                    "; ".join(_error_messages(response_root))
                    or f"eBay returned Ack={ack or 'missing'}"
                )
            pagination_result = response_root.find(f"{{{XML_NAMESPACE}}}PaginationResult")
            total_pages = _positive_int(
                _child_text(pagination_result, "TotalNumberOfPages"), default=1
            )
            item_array = response_root.find(f"{{{XML_NAMESPACE}}}ItemArray")
            if item_array is not None:
                for item in item_array.findall(f"{{{XML_NAMESPACE}}}Item"):
                    item_id = _child_text(item, "ItemID")
                    if not item_id:
                        continue
                    listings.append(
                        EbaySellerListing(
                            item_id=item_id,
                            sku=_child_text(item, "SKU"),
                            marketplace_id=_marketplace_from_site(
                                _child_text(item, "Site")
                            ),
                            title=_child_text(item, "Title"),
                            quantity_available=_seller_listing_available_quantity(item),
                            current_price=_optional_decimal(
                                _nested_child_text(item, "SellingStatus", "CurrentPrice")
                            ),
                            currency=_nested_child_attribute(
                                item, "SellingStatus", "CurrentPrice", "currencyID"
                            ),
                            listing_format=_listing_format(
                                _child_text(item, "ListingType")
                            ),
                            category_id=_nested_child_text(
                                item, "PrimaryCategory", "CategoryID"
                            ),
                            category_name=_nested_child_text(
                                item, "PrimaryCategory", "CategoryName"
                            ),
                            image_url=_listing_image_url(item),
                            listing_status=_nested_child_text(item, "SellingStatus", "ListingStatus"),
                            listing_on_hold=_nested_child_text(item, "SellingStatus", "ListingOnHold").lower() == "true",
                            admin_ended=_nested_child_text(item, "SellingStatus", "AdminEnded").lower() == "true",
                            policy_id=_nested_child_text(item, "ItemPolicyViolation", "PolicyID"),
                            policy_text=_nested_child_text(item, "ItemPolicyViolation", "PolicyText"),
                            start_time=_nested_child_text(item, "ListingDetails", "StartTime"),
                        )
                    )
            page_number += 1
        return tuple(listings)

    def get_my_ebay_active_listings(
        self, *, entries_per_page: int = 200
    ) -> tuple[EbaySellerListing, ...]:
        """Read the authoritative Active list displayed by Seller Hub.

        GetSellerList can omit a small number of otherwise active fixed-price
        offers. GetMyeBaySelling is the source behind the seller's Active view;
        marketplace is retained from a legacy routing SKU when available and
        otherwise resolved by the audit from its durable route or GetItem.
        """

        if entries_per_page < 1 or entries_per_page > 200:
            raise EbayConfigurationError("active listing page size must be between 1 and 200")
        page_number, total_pages = 1, 1
        listings = []
        while page_number <= total_pages:
            root = ElementTree.Element("GetMyeBaySellingRequest", xmlns=XML_NAMESPACE)
            ElementTree.SubElement(root, "DetailLevel").text = "ReturnAll"
            # Seller Hub can keep a policy-held listing inside ActiveList.
            # IncludeNotes asks Trading to return the associated policy note /
            # ItemPolicyViolation when the account exposes it.
            ElementTree.SubElement(root, "IncludeNotes").text = "true"
            active = ElementTree.SubElement(root, "ActiveList")
            ElementTree.SubElement(active, "Include").text = "true"
            pagination = ElementTree.SubElement(active, "Pagination")
            ElementTree.SubElement(pagination, "EntriesPerPage").text = str(entries_per_page)
            ElementTree.SubElement(pagination, "PageNumber").text = str(page_number)
            for list_name in (
                "SoldList", "UnsoldList", "ScheduledList",
                "DeletedFromSoldList", "DeletedFromUnsoldList",
            ):
                container = ElementTree.SubElement(root, list_name)
                ElementTree.SubElement(container, "Include").text = "false"
            response_root = self._call_trading(
                "GetMyeBaySelling",
                ElementTree.tostring(root, encoding="utf-8", xml_declaration=True),
            )
            ack = _node_text(response_root, "Ack")
            if ack not in {"Success", "Warning"}:
                raise EbayApiError(
                    "; ".join(_error_messages(response_root))
                    or f"eBay returned Ack={ack or 'missing'}"
                )
            active_response = response_root.find(f"{{{XML_NAMESPACE}}}ActiveList")
            pagination_result = (
                active_response.find(f"{{{XML_NAMESPACE}}}PaginationResult")
                if active_response is not None else None
            )
            total_pages = _positive_int(
                _child_text(pagination_result, "TotalNumberOfPages"), default=1
            )
            item_array = (
                active_response.find(f"{{{XML_NAMESPACE}}}ItemArray")
                if active_response is not None else None
            )
            if item_array is not None:
                for item in item_array.findall(f"{{{XML_NAMESPACE}}}Item"):
                    item_id = _child_text(item, "ItemID")
                    if not item_id:
                        continue
                    sku = _child_text(item, "SKU")
                    listings.append(
                        EbaySellerListing(
                            item_id=item_id,
                            sku=sku,
                            marketplace_id=_marketplace_from_routing_sku(sku),
                            title=_child_text(item, "Title"),
                            quantity_available=_seller_listing_available_quantity(item),
                            current_price=_optional_decimal(
                                _nested_child_text(item, "SellingStatus", "CurrentPrice")
                            ),
                            currency=_nested_child_attribute(
                                item, "SellingStatus", "CurrentPrice", "currencyID"
                            ),
                            listing_format=_listing_format(_child_text(item, "ListingType")),
                            category_id=_nested_child_text(item, "PrimaryCategory", "CategoryID"),
                            category_name=_nested_child_text(item, "PrimaryCategory", "CategoryName"),
                            image_url=_listing_image_url(item),
                            listing_status=_nested_child_text(item, "SellingStatus", "ListingStatus"),
                            listing_on_hold=_nested_child_text(item, "SellingStatus", "ListingOnHold").lower() == "true",
                            admin_ended=_nested_child_text(item, "SellingStatus", "AdminEnded").lower() == "true",
                            policy_id=_nested_child_text(item, "ItemPolicyViolation", "PolicyID"),
                            policy_text=_nested_child_text(item, "ItemPolicyViolation", "PolicyText"),
                            start_time=_nested_child_text(item, "ListingDetails", "StartTime"),
                        )
                    )
            page_number += 1
        return tuple(listings)

    def get_listing(self, item_id: str) -> EbayListingSnapshot:
        """Read one Trading listing for post-update price/quantity verification."""

        normalized_item_id = str(item_id).strip()
        if not normalized_item_id.isdigit():
            raise EbayConfigurationError("GetItem requires a numeric Item ID")
        root = ElementTree.Element("GetItemRequest", xmlns=XML_NAMESPACE)
        ElementTree.SubElement(root, "ItemID").text = normalized_item_id
        for selector in (
            "Item.ItemID",
            "Item.Quantity",
            "Item.SellingStatus.QuantitySold",
            "Item.SellingStatus.CurrentPrice",
        ):
            ElementTree.SubElement(root, "OutputSelector").text = selector
        response_root = self._call_trading(
            "GetItem",
            ElementTree.tostring(root, encoding="utf-8", xml_declaration=True),
        )
        ack = _node_text(response_root, "Ack")
        if ack not in {"Success", "Warning"}:
            raise EbayApiError(
                "; ".join(_error_messages(response_root))
                or f"eBay returned Ack={ack or 'missing'}"
            )
        item = response_root.find(f"{{{XML_NAMESPACE}}}Item")
        total = _optional_int(_child_text(item, "Quantity"))
        sold = _optional_int(_nested_child_text(item, "SellingStatus", "QuantitySold"))
        price = _optional_decimal(
            _nested_child_text(item, "SellingStatus", "CurrentPrice")
        )
        if total is None or sold is None or price is None:
            raise EbayApiError("GetItem returned incomplete price or quantity data")
        return EbayListingSnapshot(
            item_id=_child_text(item, "ItemID") or normalized_item_id,
            quantity_available=max(0, total - sold),
            current_price=price,
            currency=_nested_child_attribute(
                item, "SellingStatus", "CurrentPrice", "currencyID"
            ),
        )

    def get_listing_content(self, item_id: str) -> EbayListingContent:
        """Read title, description, pictures and specifics for listing regeneration."""

        normalized_item_id = str(item_id).strip()
        if not normalized_item_id.isdigit():
            raise EbayConfigurationError("GetItem requires a numeric Item ID")
        root = ElementTree.Element("GetItemRequest", xmlns=XML_NAMESPACE)
        ElementTree.SubElement(root, "ItemID").text = normalized_item_id
        ElementTree.SubElement(root, "DetailLevel").text = "ReturnAll"
        ElementTree.SubElement(root, "IncludeItemSpecifics").text = "true"
        response_root = self._call_trading(
            "GetItem",
            ElementTree.tostring(root, encoding="utf-8", xml_declaration=True),
        )
        ack = _node_text(response_root, "Ack")
        if ack not in {"Success", "Warning"}:
            raise EbayApiError(
                "; ".join(_error_messages(response_root))
                or f"eBay returned Ack={ack or 'missing'}"
            )
        item = response_root.find(f"{{{XML_NAMESPACE}}}Item")
        if item is None:
            raise EbayApiError("GetItem returned no Item")
        return _listing_content_from_item(item, fallback_item_id=normalized_item_id)

    def get_active_listing_contents(
        self, *, entries_per_page: int = 50
    ) -> tuple[EbayListingContent, ...]:
        """Read detailed active listing content in bounded seller pages.

        Callers retain GetItem as a fallback because eBay can omit an
        otherwise active offer from GetSellerList.
        """

        if entries_per_page < 1 or entries_per_page > 200:
            raise EbayConfigurationError("listing content page size must be between 1 and 200")
        page_number = 1
        total_pages = 1
        contents = []
        while page_number <= total_pages:
            now = datetime.now(timezone.utc)
            root = ElementTree.Element("GetSellerListRequest", xmlns=XML_NAMESPACE)
            ElementTree.SubElement(root, "DetailLevel").text = "ReturnAll"
            for selector in (
                "ItemArray.Item.ItemID",
                "ItemArray.Item.Site",
                "ItemArray.Item.SKU",
                "ItemArray.Item.Title",
                "ItemArray.Item.Description",
                "ItemArray.Item.PrimaryCategory.CategoryID",
                "ItemArray.Item.PrimaryCategory.CategoryName",
                "ItemArray.Item.PictureDetails.GalleryURL",
                "ItemArray.Item.PictureDetails.PictureURL",
                "ItemArray.Item.ItemSpecifics.NameValueList.Name",
                "ItemArray.Item.ItemSpecifics.NameValueList.Value",
                "ItemArray.Item.SellerProfiles.SellerPaymentProfile.PaymentProfileID",
                "ItemArray.Item.SellerProfiles.SellerShippingProfile.ShippingProfileID",
                "ItemArray.Item.SellerProfiles.SellerReturnProfile.ReturnProfileID",
                "ItemArray.Item.ListingDetails.StartTime",
                "PaginationResult",
            ):
                ElementTree.SubElement(root, "OutputSelector").text = selector
            ElementTree.SubElement(root, "EndTimeFrom").text = _ebay_time(now)
            ElementTree.SubElement(root, "EndTimeTo").text = _ebay_time(now + timedelta(days=120))
            pagination = ElementTree.SubElement(root, "Pagination")
            ElementTree.SubElement(pagination, "EntriesPerPage").text = str(entries_per_page)
            ElementTree.SubElement(pagination, "PageNumber").text = str(page_number)
            response_root = self._call_trading(
                "GetSellerList",
                ElementTree.tostring(root, encoding="utf-8", xml_declaration=True),
            )
            ack = _node_text(response_root, "Ack")
            if ack not in {"Success", "Warning"}:
                raise EbayApiError(
                    "; ".join(_error_messages(response_root))
                    or f"eBay returned Ack={ack or 'missing'}"
                )
            pagination_result = response_root.find(f"{{{XML_NAMESPACE}}}PaginationResult")
            total_pages = _positive_int(
                _child_text(pagination_result, "TotalNumberOfPages"), default=1
            )
            item_array = response_root.find(f"{{{XML_NAMESPACE}}}ItemArray")
            if item_array is not None:
                for item in item_array.findall(f"{{{XML_NAMESPACE}}}Item"):
                    if _child_text(item, "ItemID"):
                        contents.append(_listing_content_from_item(item))
            page_number += 1
        return tuple(contents)

    def revise_fixed_price_content(
        self,
        item_id: str,
        *,
        category_id: str,
        title: str,
        description: str,
        image_urls: tuple[str, ...] | list[str],
        aspects: tuple[tuple[str, str], ...] | list[tuple[str, str]],
        item_location: dict | None = None,
        seller_policy_ids: dict | None = None,
    ) -> None:
        """Update live Trading listing category and content without changing price or quantity."""

        normalized_item_id = str(item_id).strip()
        if not normalized_item_id.isdigit():
            raise EbayConfigurationError("ReviseFixedPriceItem requires a numeric Item ID")
        root = ElementTree.Element("ReviseFixedPriceItemRequest", xmlns=XML_NAMESPACE)
        item = ElementTree.SubElement(root, "Item")
        ElementTree.SubElement(item, "ItemID").text = normalized_item_id
        if item_location:
            country = str(item_location.get("country") or "").strip().upper()
            city = str(item_location.get("city") or "").strip()
            postal_code = str(item_location.get("postalCode") or "").strip()
            if len(country) != 2 or not city or not postal_code:
                raise EbayConfigurationError(
                    "ReviseFixedPriceItem item location requires country, city and postalCode"
                )
            ElementTree.SubElement(item, "Country").text = country
            ElementTree.SubElement(item, "Location").text = city
            ElementTree.SubElement(item, "PostalCode").text = postal_code
        normalized_category_id = str(category_id or "").strip()
        if not normalized_category_id.isdigit():
            raise EbayConfigurationError(
                "ReviseFixedPriceItem requires a numeric primary category ID"
            )
        primary_category = ElementTree.SubElement(item, "PrimaryCategory")
        ElementTree.SubElement(primary_category, "CategoryID").text = normalized_category_id
        if title.strip():
            ElementTree.SubElement(item, "Title").text = title.strip()[:80]
        description_node = ElementTree.SubElement(item, "Description")
        description_node.text = description
        pictures = ElementTree.SubElement(item, "PictureDetails")
        for url in image_urls:
            value = str(url or "").strip()
            if value:
                ElementTree.SubElement(pictures, "PictureURL").text = value
        specifics = ElementTree.SubElement(item, "ItemSpecifics")
        for name, value in aspects:
            if not str(name or "").strip() or not str(value or "").strip():
                continue
            entry = ElementTree.SubElement(specifics, "NameValueList")
            ElementTree.SubElement(entry, "Name").text = str(name)
            ElementTree.SubElement(entry, "Value").text = str(value)
        if seller_policy_ids:
            profiles = ElementTree.SubElement(item, "SellerProfiles")
            for tag, id_tag, key in (
                ("SellerPaymentProfile", "PaymentProfileID", "paymentPolicyId"),
                ("SellerShippingProfile", "ShippingProfileID", "fulfillmentPolicyId"),
                ("SellerReturnProfile", "ReturnProfileID", "returnPolicyId"),
            ):
                policy_id = str(seller_policy_ids.get(key) or "").strip()
                if not policy_id:
                    raise EbayConfigurationError(
                        "ReviseFixedPriceItem requires complete seller policy IDs"
                    )
                profile = ElementTree.SubElement(profiles, tag)
                ElementTree.SubElement(profile, id_tag).text = policy_id
        response_root = self._call_trading(
            "ReviseFixedPriceItem",
            ElementTree.tostring(root, encoding="utf-8", xml_declaration=True),
        )
        ack = _node_text(response_root, "Ack")
        if ack not in {"Success", "Warning"}:
            raise EbayApiError(
                "; ".join(_error_messages(response_root))
                or f"eBay returned Ack={ack or 'missing'}"
            )

    def revise_fixed_price_title(self, item_id: str, title: str) -> None:
        """Update only the title of one Trading listing."""

        normalized_item_id = str(item_id or "").strip()
        normalized_title = str(title or "").strip()
        if not normalized_item_id.isdigit():
            raise EbayConfigurationError("ReviseFixedPriceItem requires a numeric Item ID")
        if not normalized_title or len(normalized_title) > 80:
            raise EbayConfigurationError("listing title must contain between 1 and 80 characters")
        root = ElementTree.Element("ReviseFixedPriceItemRequest", xmlns=XML_NAMESPACE)
        item = ElementTree.SubElement(root, "Item")
        ElementTree.SubElement(item, "ItemID").text = normalized_item_id
        ElementTree.SubElement(item, "Title").text = normalized_title
        response_root = self._call_trading(
            "ReviseFixedPriceItem",
            ElementTree.tostring(root, encoding="utf-8", xml_declaration=True),
        )
        ack = _node_text(response_root, "Ack")
        if ack not in {"Success", "Warning"}:
            raise EbayApiError(
                "; ".join(_error_messages(response_root))
                or f"eBay returned Ack={ack or 'missing'} while revising title"
            )

    def revise_fixed_price_description(self, item_id: str, description: str) -> None:
        """Update only the description of one Trading listing."""

        normalized_item_id = str(item_id or "").strip()
        normalized_description = str(description or "").strip()
        if not normalized_item_id.isdigit():
            raise EbayConfigurationError("ReviseFixedPriceItem requires a numeric Item ID")
        if not normalized_description:
            raise EbayConfigurationError("listing description must not be empty")
        root = ElementTree.Element("ReviseFixedPriceItemRequest", xmlns=XML_NAMESPACE)
        item = ElementTree.SubElement(root, "Item")
        ElementTree.SubElement(item, "ItemID").text = normalized_item_id
        ElementTree.SubElement(item, "Description").text = normalized_description
        response_root = self._call_trading(
            "ReviseFixedPriceItem",
            ElementTree.tostring(root, encoding="utf-8", xml_declaration=True),
        )
        ack = _node_text(response_root, "Ack")
        if ack not in {"Success", "Warning"}:
            raise EbayApiError(
                "; ".join(_error_messages(response_root))
                or f"eBay returned Ack={ack or 'missing'} while revising description"
            )

    def revise_fixed_price_location(
        self, item_id: str, *, country: str, city: str, postal_code: str
    ) -> None:
        """Apply the configured item-origin address to one Trading listing."""

        normalized_item_id = str(item_id).strip()
        normalized_country = str(country).strip().upper()
        normalized_city = str(city).strip()
        normalized_postal_code = str(postal_code).strip()
        if not normalized_item_id.isdigit():
            raise EbayConfigurationError("ReviseFixedPriceItem requires a numeric Item ID")
        if len(normalized_country) != 2 or not normalized_city or not normalized_postal_code:
            raise EbayConfigurationError(
                "ReviseFixedPriceItem item location requires country, city and postalCode"
            )
        root = ElementTree.Element("ReviseFixedPriceItemRequest", xmlns=XML_NAMESPACE)
        item = ElementTree.SubElement(root, "Item")
        ElementTree.SubElement(item, "ItemID").text = normalized_item_id
        ElementTree.SubElement(item, "Country").text = normalized_country
        ElementTree.SubElement(item, "Location").text = normalized_city
        ElementTree.SubElement(item, "PostalCode").text = normalized_postal_code
        response_root = self._call_trading(
            "ReviseFixedPriceItem",
            ElementTree.tostring(root, encoding="utf-8", xml_declaration=True),
        )
        ack = _node_text(response_root, "Ack")
        if ack not in {"Success", "Warning"}:
            raise EbayApiError(
                "; ".join(_error_messages(response_root))
                or f"eBay returned Ack={ack or 'missing'}"
            )

    def get_listing_administrative_status(self, item_id: str) -> EbayListingAdministrativeStatus:
        """Read seller-only administrative state for a missing listing.

        eBay documents ``SellingStatus.AdminEnded=true`` as an administrative
        cancellation caused by a listing-policy violation. This call is kept
        separate from the normal price/quantity read so it is only used for
        listings absent from the bulk active-list response.
        """

        normalized_item_id = str(item_id).strip()
        if not normalized_item_id.isdigit():
            raise EbayConfigurationError("GetItem requires a numeric Item ID")
        root = ElementTree.Element("GetItemRequest", xmlns=XML_NAMESPACE)
        ElementTree.SubElement(root, "ItemID").text = normalized_item_id
        ElementTree.SubElement(root, "OutputSelector").text = "Item.ItemID"
        ElementTree.SubElement(root, "OutputSelector").text = "Item.Title"
        ElementTree.SubElement(root, "OutputSelector").text = "Item.SKU"
        ElementTree.SubElement(root, "OutputSelector").text = "Item.Site"
        ElementTree.SubElement(root, "OutputSelector").text = "Item.PictureDetails.GalleryURL"
        ElementTree.SubElement(root, "OutputSelector").text = "Item.PictureDetails.PictureURL"
        ElementTree.SubElement(root, "OutputSelector").text = "Item.SellingStatus.AdminEnded"
        ElementTree.SubElement(root, "OutputSelector").text = "Item.SellingStatus.ListingStatus"
        ElementTree.SubElement(root, "OutputSelector").text = "Item.SellingStatus.ListingOnHold"
        ElementTree.SubElement(root, "OutputSelector").text = "Item.ItemPolicyViolation"
        response_root = self._call_trading(
            "GetItem", ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)
        )
        ack = _node_text(response_root, "Ack")
        errors = response_root.findall(f"{{{XML_NAMESPACE}}}Errors")
        policy_error = next(
            (
                error for error in errors
                if _child_text(error, "ErrorCode") in {"21920396", "21920397", "21920398"}
            ),
            None,
        )
        if ack not in {"Success", "Warning"} and policy_error is None:
            raise EbayApiError(
                "; ".join(_error_messages(response_root))
                or f"eBay returned Ack={ack or 'missing'}"
            )
        item = response_root.find(f"{{{XML_NAMESPACE}}}Item")
        violation = item.find(f"{{{XML_NAMESPACE}}}ItemPolicyViolation") if item is not None else None
        policy_text = _child_text(violation, "PolicyText")
        if not policy_text and policy_error is not None:
            policy_text = _child_text(policy_error, "LongMessage") or _child_text(policy_error, "ShortMessage")
        policy_error_code = _child_text(policy_error, "ErrorCode")
        return EbayListingAdministrativeStatus(
            _child_text(item, "ItemID") or normalized_item_id,
            policy_error_code == "21920397"
            or _nested_child_text(item, "SellingStatus", "AdminEnded").lower() == "true",
            _nested_child_text(item, "SellingStatus", "ListingStatus"),
            policy_error_code in {"21920396", "21920398"}
            or _nested_child_text(item, "SellingStatus", "ListingOnHold").lower() == "true",
            _child_text(violation, "PolicyID"),
            policy_text,
            title=_child_text(item, "Title"),
            sku=_child_text(item, "SKU"),
            marketplace_id=_marketplace_from_site(_child_text(item, "Site")),
            image_url=_listing_image_url(item),
            policy_error_code=policy_error_code,
        )

    def get_administratively_ended_listings(
        self, *, entries_per_page: int = 200
    ) -> tuple[EbayListingAdministrativeStatus, ...]:
        """Read seller policy removals in bulk with one paginated Trading call."""

        if entries_per_page < 1 or entries_per_page > 200:
            raise EbayConfigurationError("admin-ended page size must be between 1 and 200")
        page_number, total_pages = 1, 1
        statuses = []
        while page_number <= total_pages:
            root = ElementTree.Element("GetSellerListRequest", xmlns=XML_NAMESPACE)
            ElementTree.SubElement(root, "DetailLevel").text = "ReturnAll"
            ElementTree.SubElement(root, "AdminEndedItemsOnly").text = "true"
            # Trading validates one standard date range even though eBay's
            # AdminEndedItemsOnly contract states that other filters are ignored.
            # Keep it semantically aligned with ended listings as some eBay
            # deployments still appear to apply the range.
            now = datetime.now(timezone.utc)
            ElementTree.SubElement(root, "EndTimeFrom").text = _ebay_time(
                now - timedelta(days=119)
            )
            ElementTree.SubElement(root, "EndTimeTo").text = _ebay_time(now)
            for selector in (
                "ItemArray.Item.ItemID",
                "ItemArray.Item.SKU",
                "ItemArray.Item.Site",
                "ItemArray.Item.Title",
                "ItemArray.Item.SellingStatus.AdminEnded",
                "ItemArray.Item.SellingStatus.ListingStatus",
                "ItemArray.Item.SellingStatus.ListingOnHold",
                "ItemArray.Item.ItemPolicyViolation",
                "ItemArray.Item.PictureDetails.GalleryURL",
                "ItemArray.Item.PictureDetails.PictureURL",
                "PaginationResult",
            ):
                ElementTree.SubElement(root, "OutputSelector").text = selector
            pagination = ElementTree.SubElement(root, "Pagination")
            ElementTree.SubElement(pagination, "EntriesPerPage").text = str(entries_per_page)
            ElementTree.SubElement(pagination, "PageNumber").text = str(page_number)
            response_root = self._call_trading(
                "GetSellerList",
                ElementTree.tostring(root, encoding="utf-8", xml_declaration=True),
            )
            ack = _node_text(response_root, "Ack")
            if ack not in {"Success", "Warning"}:
                raise EbayApiError(
                    "; ".join(_error_messages(response_root))
                    or f"eBay returned Ack={ack or 'missing'}"
                )
            pagination_result = response_root.find(f"{{{XML_NAMESPACE}}}PaginationResult")
            total_pages = _positive_int(
                _child_text(pagination_result, "TotalNumberOfPages"), default=1
            )
            item_array = response_root.find(f"{{{XML_NAMESPACE}}}ItemArray")
            if item_array is not None:
                for item in item_array.findall(f"{{{XML_NAMESPACE}}}Item"):
                    item_id = _child_text(item, "ItemID")
                    if not item_id:
                        continue
                    violation = item.find(f"{{{XML_NAMESPACE}}}ItemPolicyViolation")
                    statuses.append(
                        EbayListingAdministrativeStatus(
                            item_id,
                            _nested_child_text(item, "SellingStatus", "AdminEnded").lower() == "true",
                            _nested_child_text(item, "SellingStatus", "ListingStatus"),
                            _nested_child_text(item, "SellingStatus", "ListingOnHold").lower() == "true",
                            _child_text(violation, "PolicyID"),
                            _child_text(violation, "PolicyText"),
                            title=_child_text(item, "Title"),
                            sku=_child_text(item, "SKU"),
                            marketplace_id=_marketplace_from_site(_child_text(item, "Site")),
                            image_url=_listing_image_url(item),
                        )
                    )
            page_number += 1
        return tuple(statuses)

    def get_selling_summary(self) -> EbaySellingSummary:
        """Return eBay's authoritative remaining monthly selling allowance."""

        root = ElementTree.Element("GetMyeBaySellingRequest", xmlns=XML_NAMESPACE)
        ElementTree.SubElement(root, "DetailLevel").text = "ReturnAll"
        for list_name in (
            "ActiveList", "SoldList", "UnsoldList", "ScheduledList",
            "DeletedFromSoldList", "DeletedFromUnsoldList",
        ):
            container = ElementTree.SubElement(root, list_name)
            ElementTree.SubElement(container, "Include").text = "false"
        summary_request = ElementTree.SubElement(root, "SellingSummary")
        ElementTree.SubElement(summary_request, "Include").text = "true"
        response_root = self._call_trading(
            "GetMyeBaySelling",
            ElementTree.tostring(root, encoding="utf-8", xml_declaration=True),
        )
        ack = _node_text(response_root, "Ack")
        if ack not in {"Success", "Warning"}:
            raise EbayApiError(
                "; ".join(_error_messages(response_root))
                or f"eBay returned Ack={ack or 'missing'} while reading selling limits"
            )
        summary = response_root.find(f"{{{XML_NAMESPACE}}}Summary")
        amount_node = (
            summary.find(f"{{{XML_NAMESPACE}}}AmountLimitRemaining")
            if summary is not None else None
        )
        amount_text = (amount_node.text or "").strip() if amount_node is not None else ""
        try:
            amount = Decimal(amount_text) if amount_text else None
        except Exception as exc:
            raise EbayApiError("eBay returned an invalid remaining selling amount") from exc
        quantity_text = _child_text(summary, "QuantityLimitRemaining")
        try:
            quantity = int(quantity_text) if quantity_text else None
        except ValueError as exc:
            raise EbayApiError("eBay returned an invalid remaining selling quantity") from exc
        return EbaySellingSummary(
            amount_limit_remaining=amount,
            currency=str(amount_node.attrib.get("currencyID") or "").upper()
            if amount_node is not None else "",
            quantity_limit_remaining=quantity,
        )

    def _call_trading(self, call_name: str, request_body: bytes):
        def send(access_token: str):
            return self.session.post(
                self.config.api_url,
                headers={
                    "Content-Type": "text/xml",
                    "X-EBAY-API-CALL-NAME": call_name,
                    "X-EBAY-API-COMPATIBILITY-LEVEL": self.config.compatibility_level,
                    "X-EBAY-API-SITEID": str(self.config.site_id),
                    "X-EBAY-API-IAF-TOKEN": access_token,
                },
                data=request_body,
                timeout=self.config.timeout,
            )

        try:
            response = send(self._get_access_token())
            if response.status_code == 401 and (self.token_provider or self.config.refresh_token):
                response = send(self._get_access_token(force_refresh=True))
            response.raise_for_status()
            return ElementTree.fromstring(response.content)
        except (requests.RequestException, ElementTree.ParseError) as exc:
            raise EbayApiError(f"Invalid response from eBay: {exc}") from exc


def _child_text(parent, name: str) -> str:
    if parent is None:
        return ""
    node = parent.find(f"{{{XML_NAMESPACE}}}{name}")
    return (node.text or "").strip() if node is not None else ""


def _seller_listing_available_quantity(item) -> int | None:
    """Read the bulk value or derive it without issuing a per-item API call."""

    available = _optional_int(_child_text(item, "QuantityAvailable"))
    if available is not None:
        return max(0, available)
    total = _optional_int(_child_text(item, "Quantity"))
    sold = _optional_int(_nested_child_text(item, "SellingStatus", "QuantitySold"))
    if total is None:
        return None
    return max(0, total - (sold or 0))


def _optional_int(value: str) -> int | None:
    try:
        return int(value) if value else None
    except ValueError:
        return None


def _optional_decimal(value: str) -> Decimal | None:
    try:
        return Decimal(value) if value else None
    except Exception:
        return None


def _nested_child_text(parent, container: str, name: str) -> str:
    nested = parent.find(f"{{{XML_NAMESPACE}}}{container}")
    return _child_text(nested, name)


def _nested_child_attribute(parent, container: str, name: str, attribute: str) -> str:
    nested = parent.find(f"{{{XML_NAMESPACE}}}{container}")
    if nested is None:
        return ""
    node = nested.find(f"{{{XML_NAMESPACE}}}{name}")
    return str(node.attrib.get(attribute, "")).strip() if node is not None else ""


def _listing_format(value: str) -> str:
    return {
        "fixedpriceitem": "FIXED_PRICE",
        "auction": "AUCTION",
        "chinese": "AUCTION",
    }.get(value.strip().casefold(), value.strip().upper())


def _positive_int(value: str, *, default: int) -> int:
    parsed = _optional_int(value)
    return parsed if parsed is not None and parsed > 0 else default


def _ebay_time(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _marketplace_from_site(site: str) -> str:
    normalized = site.strip().casefold().replace(" ", "")
    by_name = {
        "australia": "EBAY_AU",
        "france": "EBAY_FR",
        "germany": "EBAY_DE",
        "uk": "EBAY_GB",
        "unitedkingdom": "EBAY_GB",
        "us": "EBAY_US",
        "unitedstates": "EBAY_US",
        "ebaymotors": "EBAY_US",
    }
    return by_name.get(normalized, "")


def _marketplace_from_routing_sku(sku: str) -> str:
    match = re.search(r"(?:^|-)ebay-(de|fr|us|uk|gb|au)(?:-|$)", sku, re.IGNORECASE)
    if match is None:
        return "EBAY_UNKNOWN"
    return {
        "de": "EBAY_DE",
        "fr": "EBAY_FR",
        "us": "EBAY_US",
        "uk": "EBAY_GB",
        "gb": "EBAY_GB",
        "au": "EBAY_AU",
    }[match.group(1).lower()]


def _listing_image_url(item) -> str:
    urls = _listing_image_urls(item)
    return urls[0] if urls else ""


def _listing_content_from_item(item, *, fallback_item_id: str = "") -> EbayListingContent:
    description_html = _child_text(item, "Description")
    category = item.find(f"{{{XML_NAMESPACE}}}PrimaryCategory")
    return EbayListingContent(
        item_id=_child_text(item, "ItemID") or fallback_item_id,
        title=_child_text(item, "Title"),
        description_html=description_html,
        description_text=_plain_listing_text(description_html),
        category_id=_child_text(category, "CategoryID"),
        category_name=_child_text(category, "CategoryName"),
        sku=_child_text(item, "SKU"),
        images=_listing_image_urls(item),
        aspects=_item_specifics(item),
        payment_policy_id=_seller_profile_id(
            item, "SellerPaymentProfile", "PaymentProfileID"
        ),
        fulfillment_policy_id=_seller_profile_id(
            item, "SellerShippingProfile", "ShippingProfileID"
        ),
        return_policy_id=_seller_profile_id(
            item, "SellerReturnProfile", "ReturnProfileID"
        ),
        start_time=_nested_child_text(item, "ListingDetails", "StartTime"),
        marketplace_id=_marketplace_from_site(_child_text(item, "Site")),
    )


def _listing_image_urls(item) -> tuple[str, ...]:
    picture_details = item.find(f"{{{XML_NAMESPACE}}}PictureDetails")
    if picture_details is None:
        return ()
    urls = []
    for node in picture_details.findall(f"{{{XML_NAMESPACE}}}PictureURL"):
        url = (node.text or "").strip()
        if url.startswith("http://i.ebayimg.com/"):
            url = "https://" + url.removeprefix("http://")
        if url.startswith("https://") and url not in urls:
            urls.append(url)
    gallery = _child_text(picture_details, "GalleryURL")
    if gallery.startswith("http://i.ebayimg.com/"):
        gallery = "https://" + gallery.removeprefix("http://")
    if gallery.startswith("https://") and gallery not in urls:
        urls.insert(0, gallery)
    return tuple(urls)


def _item_specifics(item) -> tuple[tuple[str, str], ...]:
    container = item.find(f"{{{XML_NAMESPACE}}}ItemSpecifics")
    if container is None:
        return ()
    aspects = []
    for entry in container.findall(f"{{{XML_NAMESPACE}}}NameValueList"):
        name = _child_text(entry, "Name")
        values = [
            (node.text or "").strip()
            for node in entry.findall(f"{{{XML_NAMESPACE}}}Value")
            if (node.text or "").strip()
        ]
        if name and values:
            aspects.append((name, values[0]))
    return tuple(aspects)


def _seller_profile_id(item, profile_name: str, id_name: str) -> str:
    profiles = item.find(f"{{{XML_NAMESPACE}}}SellerProfiles")
    if profiles is None:
        return ""
    profile = profiles.find(f"{{{XML_NAMESPACE}}}{profile_name}")
    return _child_text(profile, id_name)


def _plain_listing_text(value: str, *, limit: int = 8000) -> str:
    text = re.sub(r"(?is)<script[^>]*>.*?</script>", " ", value or "")
    text = re.sub(r"(?is)<style[^>]*>.*?</style>", " ", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]
