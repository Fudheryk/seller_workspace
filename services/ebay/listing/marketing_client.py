from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Callable
from urllib.parse import quote

import requests

from projects.seller_workspace.services.ebay.client import EbayApiError, EbayConfigurationError
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing_economics import normalize_percentage
from projects.seller_workspace.services.ebay.rest_client import load_ebay_rest_api_url

MARKETING_SCOPE = "https://api.ebay.com/oauth/api_scope/sell.marketing"
ALREADY_PROMOTED_RE = re.compile(r"already|already exists|already in", re.I)
DEFAULT_BID_PERCENTAGE = Decimal("2.0")
GENERAL_CAMPAIGN_NAME = "Campagne générale"
ZERO_STOCK_BASIS_WARNING = (
    "Campagne générale inscrite côté Marketing. Le toggle Basis du Seller Hub "
    "peut rester OFF tant que le stock est à 0 (Validation requise) : republier "
    "en Publication immédiate, ou remettre du stock, pour le voir s'allumer."
)


class EbayMarketingRequestError(EbayApiError):
    def __init__(self, message: str, *, status_code: int | None = None, error_ids: tuple[str, ...] = ()):
        super().__init__(message)
        self.status_code = status_code
        self.error_ids = error_ids


@dataclass(frozen=True)
class GeneralCampaignEnrollment:
    enrolled: bool
    campaign_id: str = ""
    warning: str = ""


def cps_listing_report_body(marketplace_id: str, day: str, listing_ids: list[str]) -> dict:
    """Build one report request for the UTC window of ``day``.

    The amount belongs to that window. It is not a daily slice of a longer period.
    """

    start = date.fromisoformat(day)
    return {
        "reportType": "LISTING_PERFORMANCE_REPORT",
        "reportFormat": "TSV_GZIP",
        "fundingModels": ["COST_PER_SALE"],
        "marketplaceId": marketplace_id,
        "dateFrom": f"{start.isoformat()}T00:00:00.000Z",
        "dateTo": f"{(start + timedelta(days=1)).isoformat()}T00:00:00.000Z",
        "dimensions": [{"dimensionKey": "listing_id"}, {"dimensionKey": "campaign_id"}],
        "metricKeys": ["ad_fees"],
        "listingIds": [str(listing_id) for listing_id in listing_ids],
    }


class EbayMarketingClient:
    """Promoted Listings Standard (campagne générale) via Marketing API."""

    def __init__(
        self,
        token_provider: Callable[[bool], str],
        *,
        base_url: str | None = None,
        session=None,
        timeout: float = 30.0,
    ):
        if timeout <= 0:
            raise EbayConfigurationError("eBay Marketing timeout must be greater than zero")
        self.token_provider = token_provider
        self.base_url = (base_url or load_ebay_rest_api_url()).rstrip("/")
        self.session = session or requests.Session()
        self.timeout = timeout

    def list_running_cps_campaigns(self, marketplace_id: str) -> tuple[dict, ...]:
        campaigns = []
        offset = 0
        limit = 50
        while True:
            payload = self._request(
                "get",
                "/sell/marketing/v1/ad_campaign",
                marketplace_id=marketplace_id,
                params={
                    "campaign_status": "RUNNING",
                    "funding_strategy": "COST_PER_SALE",
                    "limit": limit,
                    "offset": offset,
                },
                expected=(200,),
            )
            page = payload.get("campaigns") if isinstance(payload, dict) else None
            if not isinstance(page, list) or not page:
                break
            campaigns.extend(item for item in page if isinstance(item, dict))
            total = int(payload.get("total") or len(campaigns))
            offset += len(page)
            if offset >= total:
                break
        return tuple(
            campaign
            for campaign in campaigns
            if str(campaign.get("marketplaceId") or "") == marketplace_id
            and _funding_model(campaign) == "COST_PER_SALE"
        )

    def create_general_campaign(self, marketplace_id: str, bid_percentage: str) -> str:
        started = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        status, payload, headers = self._request(
            "post",
            "/sell/marketing/v1/ad_campaign",
            marketplace_id=marketplace_id,
            payload={
                "campaignName": f"{GENERAL_CAMPAIGN_NAME} {marketplace_id}",
                "startDate": started,
                "marketplaceId": marketplace_id,
                "fundingStrategy": {
                    "fundingModel": "COST_PER_SALE",
                    "bidPercentage": bid_percentage,
                },
            },
            expected=(201,),
            return_headers=True,
        )
        campaign_id = str(payload.get("campaignId") or "").strip()
        if campaign_id:
            return campaign_id
        location = str((headers or {}).get("Location") or (headers or {}).get("location") or "")
        matched = re.search(r"/ad_campaign/([^/?#]+)", location)
        if matched:
            return matched.group(1)
        raise EbayMarketingRequestError(
            "eBay Marketing createCampaign did not return a campaignId",
            status_code=status,
        )

    def create_cps_listing_report(self, marketplace_id: str, day: str, listing_ids: list[str]) -> str:
        """Ask for Promoted Listings spend on one exact UTC window.

        ``day`` is rejected as a dimension. The minimum accepted dimensions are
        ``listing_id`` and ``campaign_id``. The file therefore covers
        ``dateFrom``..``dateTo`` and must not be split into other days.
        """

        status, payload, headers = self._request(
            "post",
            "/sell/marketing/v1/ad_report_task",
            marketplace_id=marketplace_id,
            payload=cps_listing_report_body(marketplace_id, day, listing_ids),
            expected=(201, 202),
            return_headers=True,
        )
        task_id = str(payload.get("reportTaskId") or "").strip()
        if not task_id:
            location = str((headers or {}).get("Location") or (headers or {}).get("location") or "")
            matched = re.search(r"/ad_report_task/([^/?#]+)", location)
            task_id = matched.group(1) if matched else ""
        if not task_id:
            raise EbayMarketingRequestError(
                "eBay Marketing createReportTask did not return a reportTaskId",
                status_code=status,
            )
        return task_id

    def get_report_task(self, marketplace_id: str, report_task_id: str) -> dict:
        payload = self._request(
            "get",
            f"/sell/marketing/v1/ad_report_task/{quote(report_task_id, safe='')}",
            marketplace_id=marketplace_id,
            expected=(200,),
        )
        return payload if isinstance(payload, dict) else {}

    def download_ad_report(self, marketplace_id: str, report_id: str) -> bytes:
        response = None
        force_refresh = False
        path = f"/sell/marketing/v1/ad_report/{quote(report_id, safe='')}"
        while True:
            token = self.token_provider(force_refresh)
            headers = {
                "Authorization": f"Bearer {token}",
                "Accept": "*/*",
                "X-EBAY-C-MARKETPLACE-ID": marketplace_id,
            }
            try:
                response = self.session.get(f"{self.base_url}{path}", headers=headers, timeout=self.timeout)
            except requests.RequestException as exc:
                raise EbayMarketingRequestError(
                    f"Unable to call eBay Marketing GET {path}",
                    status_code=None,
                ) from exc
            if response.status_code == 401 and not force_refresh:
                force_refresh = True
                continue
            break
        if response is None or response.status_code != 200:
            status_code = response.status_code if response is not None else None
            raise EbayMarketingRequestError(
                f"eBay Marketing GET {path} failed with HTTP {status_code}: {_error_message(response)}",
                status_code=status_code,
                error_ids=_error_ids(response),
            )
        return bytes(response.content or b"")

    def create_ad(self, campaign_id: str, listing_id: str, marketplace_id: str, bid_percentage: str) -> None:
        payload = self._request(
            "post",
            f"/sell/marketing/v1/ad_campaign/{quote(campaign_id, safe='')}/ad",
            marketplace_id=marketplace_id,
            payload={"listingId": listing_id, "bidPercentage": bid_percentage},
            expected=(200, 201, 204),
        )
        _raise_if_ad_payload_failed(payload, "createAd")

    def create_ads_by_inventory_reference(
        self, campaign_id: str, sku: str, marketplace_id: str, bid_percentage: str
    ) -> None:
        payload = self._request(
            "post",
            (f"/sell/marketing/v1/ad_campaign/{quote(campaign_id, safe='')}" "/create_ads_by_inventory_reference"),
            marketplace_id=marketplace_id,
            payload={
                "bidPercentage": bid_percentage,
                "inventoryReferenceId": sku,
                "inventoryReferenceType": "INVENTORY_ITEM",
            },
            expected=(200, 201, 204),
        )
        _raise_if_ad_payload_failed(payload, "create_ads_by_inventory_reference")

    def create_listing_ad(
        self,
        campaign_id: str,
        listing_id: str,
        marketplace_id: str,
        bid_percentage: str,
        *,
        sku: str = "",
    ) -> None:
        if sku:
            try:
                self.create_ads_by_inventory_reference(campaign_id, sku, marketplace_id, bid_percentage)
                return
            except EbayMarketingRequestError as exc:
                if _already_promoted(exc) or not listing_id:
                    raise
        if not listing_id:
            raise EbayMarketingRequestError("eBay Marketing createAd requires listingId or inventoryReferenceId")
        self.create_ad(campaign_id, listing_id, marketplace_id, bid_percentage)

    def find_campaigns_for_listing(self, listing_id: str, marketplace_id: str, *, sku: str = "") -> tuple[dict, ...]:
        found = self._find_campaigns_by_reference(marketplace_id, {"listing_id": listing_id} if listing_id else None)
        if found or not sku:
            return found
        return self._find_campaigns_by_reference(
            marketplace_id,
            {
                "inventory_reference_id": sku,
                "inventory_reference_type": "INVENTORY_ITEM",
            },
        )

    def _find_campaigns_by_reference(self, marketplace_id: str, params: dict | None) -> tuple[dict, ...]:
        if not params:
            return ()
        try:
            payload = self._request(
                "get",
                "/sell/marketing/v1/ad_campaign/find_campaign_by_ad_reference",
                marketplace_id=marketplace_id,
                params=params,
                expected=(200,),
            )
        except EbayMarketingRequestError as exc:
            if exc.status_code in {404}:
                return ()
            raise
        return _campaigns_from_payload(payload)

    def delete_ad_by_listing_id(self, campaign_id: str, listing_id: str, marketplace_id: str) -> None:
        try:
            self._request(
                "post",
                (f"/sell/marketing/v1/ad_campaign/{quote(campaign_id, safe='')}" "/bulk_delete_ads_by_listing_id"),
                marketplace_id=marketplace_id,
                payload={"requests": [{"listingId": listing_id}]},
                expected=(200, 204),
            )
        except EbayMarketingRequestError as exc:
            if exc.status_code not in {404}:
                raise

    def update_ad_bid(self, campaign_id: str, listing_id: str, marketplace_id: str, bid_percentage: str) -> None:
        self._request(
            "post",
            (f"/sell/marketing/v1/ad_campaign/{quote(campaign_id, safe='')}" "/bulk_update_ads_bid_by_listing_id"),
            marketplace_id=marketplace_id,
            payload={"requests": [{"listingId": listing_id, "bidPercentage": bid_percentage}]},
            expected=(200, 204),
        )

    def place_listing_in_general_campaign(
        self,
        campaign_id: str,
        listing_id: str,
        marketplace_id: str,
        bid_percentage: str,
        *,
        sku: str = "",
    ) -> None:
        current = self.find_campaigns_for_listing(listing_id, marketplace_id, sku=sku)
        in_ours = False
        foreign_ids = []
        for campaign in current:
            found_id = str(campaign.get("campaignId") or "").strip()
            if not found_id:
                continue
            if found_id == campaign_id:
                in_ours = True
            else:
                foreign_ids.append(found_id)
        for foreign_id in foreign_ids:
            self.delete_ad_by_listing_id(foreign_id, listing_id, marketplace_id)
        if in_ours and not foreign_ids:
            self.update_ad_bid(campaign_id, listing_id, marketplace_id, bid_percentage)
            return
        try:
            self.create_listing_ad(campaign_id, listing_id, marketplace_id, bid_percentage, sku=sku)
        except EbayMarketingRequestError as exc:
            if not _already_promoted(exc):
                raise
            self.update_ad_bid(campaign_id, listing_id, marketplace_id, bid_percentage)

    def _request(
        self,
        method: str,
        path: str,
        *,
        marketplace_id: str,
        payload: dict | None = None,
        params: dict | None = None,
        expected: tuple[int, ...],
        return_headers: bool = False,
    ) -> dict | tuple[int, dict, dict]:
        response = None
        force_refresh = False
        while True:
            token = self.token_provider(force_refresh)
            headers = {
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
                "Content-Type": "application/json",
                "X-EBAY-C-MARKETPLACE-ID": marketplace_id,
            }
            try:
                response = getattr(self.session, method)(
                    f"{self.base_url}{path}",
                    headers=headers,
                    json=payload if method in {"put", "post"} else None,
                    params=params,
                    timeout=self.timeout,
                )
            except requests.RequestException as exc:
                raise EbayMarketingRequestError(
                    f"Unable to call eBay Marketing {method.upper()} {path}",
                    status_code=None,
                ) from exc
            if response.status_code == 401 and not force_refresh:
                force_refresh = True
                continue
            break
        if response is None or response.status_code not in expected:
            status = response.status_code if response is not None else None
            raise EbayMarketingRequestError(
                f"eBay Marketing {method.upper()} {path} failed with HTTP {status}: " f"{_error_message(response)}",
                status_code=status,
                error_ids=_error_ids(response),
            )
        decoded = {}
        content = getattr(response, "content", b"")
        if response.status_code != 204 and content:
            try:
                decoded = response.json()
            except (TypeError, ValueError) as exc:
                raise EbayApiError(f"eBay Marketing {method.upper()} {path} returned invalid JSON") from exc
            if decoded is None:
                decoded = {}
            elif isinstance(decoded, list):
                decoded = {"items": decoded}
            elif not isinstance(decoded, dict):
                raise EbayApiError(f"eBay Marketing {method.upper()} {path} returned non-object JSON")
        if return_headers:
            return response.status_code, decoded, dict(getattr(response, "headers", {}) or {})
        return decoded


def align_promoted_listing_rate(
    client: EbayMarketingClient,
    listing_id: str,
    marketplace_id: str,
    bid_percentage: str,
    *,
    sku: str = "",
) -> int:
    """Set the live cost-per-sale bid to the shop rate. Returns the number of calls."""

    campaigns = client.find_campaigns_for_listing(listing_id, marketplace_id, sku=sku)
    calls = 1
    for campaign in campaigns:
        campaign_id = str(campaign.get("campaignId") or "").strip()
        funding_model = _funding_model(campaign)
        if not campaign_id or (funding_model and funding_model != "COST_PER_SALE"):
            continue
        client.update_ad_bid(campaign_id, listing_id, marketplace_id, bid_percentage)
        calls += 1
    return calls


def enroll_listing_in_general_campaign(
    token_provider: Callable[[bool], str],
    *,
    listing_id: str,
    marketplace_id: str,
    bid_percentage: object | None,
    scopes: str = "",
    session=None,
    client: EbayMarketingClient | None = None,
    sku: str = "",
) -> GeneralCampaignEnrollment:
    """Add a published listing to the seller's running general CPS campaign.

    Inventory listings are enrolled with create_ads_by_inventory_reference.
    Missing OAuth scope or Marketing API errors become warnings: publication
    of the listing itself must not be rolled back.
    """

    listing = str(listing_id or "").strip()
    inventory_sku = str(sku or "").strip()
    if not listing and not inventory_sku:
        return GeneralCampaignEnrollment(False, warning="Campagne générale non activée : listingId manquant.")
    if MARKETING_SCOPE not in set(str(scopes or "").split()):
        return GeneralCampaignEnrollment(
            False,
            warning=(
                "Campagne générale non activée : reconnecter le shop avec le scope "
                "sell.marketing, puis republier ou inscrire l'annonce dans Seller Hub."
            ),
        )
    try:
        bid = format(
            normalize_percentage(
                DEFAULT_BID_PERCENTAGE if bid_percentage in {None, ""} else bid_percentage,
                "advertising rate",
                minimum=Decimal("2"),
            ),
            "f",
        )
        marketing = client or EbayMarketingClient(token_provider, session=session)
        campaign_id = _select_or_create_general_campaign(marketing, marketplace_id, bid)
        try:
            marketing.create_listing_ad(campaign_id, listing, marketplace_id, bid, sku=inventory_sku)
        except EbayMarketingRequestError as exc:
            if not _already_promoted(exc):
                raise
            marketing.place_listing_in_general_campaign(campaign_id, listing, marketplace_id, bid, sku=inventory_sku)
        return GeneralCampaignEnrollment(True, campaign_id=campaign_id)
    except (EbayApiError, EbayConfigurationError, ListingContractError) as exc:
        return GeneralCampaignEnrollment(False, warning=f"Campagne générale non activée : {exc}")


def campaign_warning_after_publish(
    token_provider: Callable[[bool], str],
    *,
    listing_id: str,
    marketplace_id: str,
    advertising_rate: object | None,
    scopes: str,
    enabled: bool,
    session=None,
    client: EbayMarketingClient | None = None,
    sku: str = "",
    available_quantity: int | None = None,
) -> str | None:
    if not enabled:
        return None
    enrollment = enroll_listing_in_general_campaign(
        token_provider,
        listing_id=listing_id,
        marketplace_id=marketplace_id,
        bid_percentage=advertising_rate,
        scopes=scopes,
        session=session,
        client=client,
        sku=sku,
    )
    notes = []
    if enrollment.warning:
        notes.append(enrollment.warning)
    elif enrollment.enrolled and available_quantity == 0:
        notes.append(ZERO_STOCK_BASIS_WARNING)
    return "\n".join(notes) or None


def _select_or_create_general_campaign(client: EbayMarketingClient, marketplace_id: str, bid_percentage: str) -> str:
    for campaign in client.list_running_cps_campaigns(marketplace_id):
        if not _is_general_campaign_name(campaign.get("campaignName"), marketplace_id):
            continue
        campaign_id = str(campaign.get("campaignId") or "").strip()
        if campaign_id:
            return campaign_id
    return client.create_general_campaign(marketplace_id, bid_percentage)


def _is_general_campaign_name(name: object, marketplace_id: str) -> bool:
    expected = _fold_campaign_name(f"{GENERAL_CAMPAIGN_NAME} {marketplace_id}")
    return _fold_campaign_name(name) == expected


def _fold_campaign_name(name: object) -> str:
    decomposed = unicodedata.normalize("NFKD", str(name or ""))
    ascii_only = decomposed.encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", ascii_only).strip().casefold()


def _campaigns_from_payload(payload: dict) -> tuple[dict, ...]:
    if not isinstance(payload, dict):
        return ()
    page = payload.get("campaigns")
    if isinstance(page, list):
        return tuple(item for item in page if isinstance(item, dict))
    if payload.get("campaignId"):
        return (payload,)
    return ()


def _funding_model(campaign: dict) -> str:
    strategy = campaign.get("fundingStrategy")
    if isinstance(strategy, dict):
        return str(strategy.get("fundingModel") or "").strip()
    return str(campaign.get("fundingStrategy") or "").strip()


def _already_promoted(exc: EbayMarketingRequestError) -> bool:
    if exc.status_code in {409}:
        return True
    if any(error_id in {"35015"} for error_id in exc.error_ids):
        return True
    return bool(ALREADY_PROMOTED_RE.search(str(exc)))


def _raise_if_ad_payload_failed(payload: object, operation: str) -> None:
    errors = _collect_payload_errors(payload)
    if not errors:
        return
    error_ids = tuple(error_id for error_id, _message in errors if error_id)
    messages = "; ".join(f"{error_id}: {message}" if error_id else message for error_id, message in errors)
    raise EbayMarketingRequestError(
        f"eBay Marketing {operation} failed: {messages}",
        status_code=400,
        error_ids=error_ids,
    )


def _collect_payload_errors(payload: object) -> tuple[tuple[str, str], ...]:
    if not isinstance(payload, dict):
        return ()
    collected = list(_error_pairs(payload.get("errors")))
    for key in ("ads", "items", "responses"):
        rows = payload.get(key)
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            row_errors = _error_pairs(row.get("errors"))
            collected.extend(row_errors)
            status = row.get("statusCode") or row.get("httpStatusCode")
            try:
                code = int(status)
            except (TypeError, ValueError):
                code = 0
            if code >= 400 and not row_errors:
                collected.append(("", f"HTTP {code}"))
    return tuple(collected)


def _error_pairs(errors: object) -> list[tuple[str, str]]:
    if isinstance(errors, dict):
        errors = [errors]
    if not isinstance(errors, list):
        return []
    pairs = []
    for error in errors:
        if not isinstance(error, dict):
            continue
        message = str(error.get("longMessage") or error.get("message") or "unknown error")
        error_id = str(error.get("errorId") or error.get("code") or "").strip()
        pairs.append((error_id, message))
    return pairs


def _error_message(response) -> str:
    if response is None:
        return "unknown error"
    try:
        payload = response.json()
    except (AttributeError, TypeError, ValueError):
        return "unknown error"
    errors = payload.get("errors") if isinstance(payload, dict) else None
    if not isinstance(errors, list):
        return "unknown error"
    messages = []
    for error in errors:
        if not isinstance(error, dict):
            continue
        message = str(error.get("longMessage") or error.get("message") or "unknown error")
        error_id = str(error.get("errorId") or error.get("code") or "").strip()
        details = []
        parameters = error.get("parameters")
        if isinstance(parameters, list):
            for item in parameters:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name") or "").strip()
                value = str(item.get("value") or "").strip()
                if name and value:
                    details.append(f"{name}={value}")
        if details:
            message = f"{message} ({', '.join(details)})"
        messages.append(f"{error_id}: {message}" if error_id else message)
    return "; ".join(messages) if messages else "unknown error"


def _error_ids(response) -> tuple[str, ...]:
    if response is None:
        return ()
    try:
        payload = response.json()
    except (AttributeError, TypeError, ValueError):
        return ()
    errors = payload.get("errors") if isinstance(payload, dict) else None
    if not isinstance(errors, list):
        return ()
    return tuple(
        str(error.get("errorId") or error.get("code") or "").strip()
        for error in errors
        if isinstance(error, dict) and (error.get("errorId") or error.get("code"))
    )
