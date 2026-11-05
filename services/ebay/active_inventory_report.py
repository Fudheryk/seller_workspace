from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

import io
import json
import time
import zipfile
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlparse
from xml.etree import ElementTree

import requests

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.accounts import get_shop_connection, get_valid_access_token
from projects.seller_workspace.services.ebay.client import EbayApiError, EbayConfigurationError
from projects.seller_workspace.services.ebay.rest_client import load_ebay_rest_api_url

FEED_TYPE = "LMS_ACTIVE_INVENTORY_REPORT"
SUPPORTED_MARKETPLACES = {"EBAY_DE", "EBAY_FR", "EBAY_GB", "EBAY_US"}
COMPLETED_STATUSES = {"COMPLETED", "COMPLETED_WITH_ERROR", "PARTIALLY_PROCESSED"}


@dataclass(frozen=True)
class ActiveInventoryRow:
    ebay_id: str
    sku: str
    quantity: int
    price: str
    currency: str


@dataclass(frozen=True)
class ActiveInventoryBaselineResult:
    task_id: str
    reported: int
    imported: int
    unsupported: int
    unmatched: int


class EbayActiveInventoryReportClient:
    """Read-only Sell Feed client for an OAuth seller inventory snapshot."""

    def __init__(self, shop_id: int, *, session=None, database: str = DATABASE):
        connection = get_shop_connection(shop_id, database=database)
        if connection is None:
            raise EbayConfigurationError(f"No connected eBay account for shop {shop_id}")
        required = "https://api.ebay.com/oauth/api_scope/sell.inventory"
        if required not in set(connection.scopes.split()):
            raise EbayConfigurationError(f"Shop {shop_id} OAuth grant is missing {required}")
        self.shop_id = shop_id
        self.database = database
        self.session = session or requests.Session()
        self.base_url = load_ebay_rest_api_url().rstrip("/")

    def create(self) -> str:
        response = self._request(
            "post",
            "/sell/feed/v1/inventory_task",
            json={
                "feedType": FEED_TYPE,
                "schemaVersion": "1.0",
                "filterCriteria": {"listingFormat": "FIXED_PRICE"},
            },
        )
        location = str(response.headers.get("Location") or "")
        task_id = urlparse(location).path.rstrip("/").rsplit("/", 1)[-1]
        if not task_id or task_id == "inventory_task":
            raise EbayApiError("eBay Feed createInventoryTask returned no task ID")
        return task_id

    def status(self, task_id: str) -> dict:
        response = self._request("get", f"/sell/feed/v1/inventory_task/{task_id}")
        try:
            payload = response.json()
        except (TypeError, ValueError) as exc:
            raise EbayApiError("eBay Feed inventory task returned invalid JSON") from exc
        if not isinstance(payload, dict):
            raise EbayApiError("eBay Feed inventory task returned invalid data")
        return payload

    def download(self, task_id: str) -> bytes:
        response = self._request(
            "get", f"/sell/feed/v1/task/{task_id}/download_result_file",
            accept="application/octet-stream",
        )
        return bytes(response.content)

    def _request(self, method: str, path: str, *, json=None, accept="application/json"):
        response = None
        for force_refresh in (False, True):
            token = get_valid_access_token(
                self.shop_id, force_refresh=force_refresh, database=self.database
            )
            try:
                response = self.session.request(
                    method,
                    f"{self.base_url}{path}",
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Accept": accept,
                        "Content-Type": "application/json",
                    },
                    json=json,
                    timeout=60,
                )
            except requests.RequestException as exc:
                raise EbayApiError(f"Unable to call eBay Feed {method.upper()} {path}") from exc
            if response.status_code != 401 or force_refresh:
                break
        if response is None or not 200 <= response.status_code < 300:
            status = response.status_code if response is not None else "unknown"
            detail = response.text[:500] if response is not None else "no response"
            raise EbayApiError(
                f"eBay Feed {method.upper()} {path} failed with HTTP {status}: {detail}"
            )
        return response


def wait_for_active_inventory_report(
    client: EbayActiveInventoryReportClient,
    task_id: str,
    *,
    timeout_seconds: int = 180,
    poll_seconds: int = 5,
) -> dict:
    deadline = time.monotonic() + timeout_seconds
    while True:
        task = client.status(task_id)
        status = str(task.get("status") or "").upper()
        if status in COMPLETED_STATUSES:
            return task
        if status in {"FAILED", "ABORTED"}:
            raise EbayApiError(f"eBay active inventory report task {task_id} is {status}")
        if time.monotonic() >= deadline:
            raise EbayApiError(f"eBay active inventory report task {task_id} is still {status}")
        time.sleep(poll_seconds)


def parse_active_inventory_report(content: bytes) -> list[ActiveInventoryRow]:
    payload = _extract_xml(content)
    try:
        root = ElementTree.fromstring(payload)
    except ElementTree.ParseError as exc:
        raise EbayApiError("eBay active inventory report contains invalid XML") from exc
    rows = []
    seen = set()
    for details in root.findall(".//{*}SKUDetails"):
        ebay_id = _text(details, "ItemID")
        price_node = details.find("{*}Price")
        price = (price_node.text or "").strip() if price_node is not None else ""
        quantity = _text(details, "Quantity")
        if not ebay_id.isdigit() or ebay_id in seen or not quantity or not price:
            continue
        try:
            canonical_price = format(Decimal(price).quantize(Decimal("0.01")), "f")
            parsed_quantity = int(quantity)
        except (InvalidOperation, ValueError):
            continue
        seen.add(ebay_id)
        rows.append(
            ActiveInventoryRow(
                ebay_id=ebay_id,
                sku=_text(details, "SKU"),
                quantity=parsed_quantity,
                price=canonical_price,
                currency=str(price_node.attrib.get("currencyID") or ""),
            )
        )
    if not rows:
        raise EbayApiError("eBay active inventory report contains no usable listing")
    return rows


def persist_active_inventory_baseline(
    shop_id: int,
    task_id: str,
    rows: list[ActiveInventoryRow],
    *,
    observed_at: int | None = None,
    database: str | Path = DATABASE,
) -> ActiveInventoryBaselineResult:
    """Mark independently reported Item IDs as the migration baseline.

    `seenViaCsv` is the historical baseline flag. It is also set for this eBay
    generated seller report so the existing migration remains backward compatible.
    """

    timestamp = int(time.time()) if observed_at is None else int(observed_at)
    by_id = {row.ebay_id: row for row in rows}
    imported = unsupported = 0
    with connect_database(database) as conn:
        placeholders = ",".join("?" for _ in by_id)
        discovered = conn.execute(
            f"""
            SELECT ebayId, marketplaceId FROM ebayDiscoveredListings
            WHERE shopId=? AND ebayId IN ({placeholders})
              AND seenViaApi=1 AND remoteState='active'
            """,
            (shop_id, *by_id),
        ).fetchall()
        matched_ids = set()
        for ebay_id, marketplace_id in discovered:
            ebay_id = str(ebay_id)
            matched_ids.add(ebay_id)
            if marketplace_id not in SUPPORTED_MARKETPLACES:
                unsupported += 1
                continue
            row = by_id[ebay_id]
            conn.execute(
                """
                UPDATE ebayDiscoveredListings
                SET seenViaCsv=1, lastSeenCsvAt=?,
                    rawCsvJson=?, updated=strftime('%s', 'now')
                WHERE shopId=? AND ebayId=?
                """,
                (
                    timestamp,
                    json.dumps(
                        {
                            "source": FEED_TYPE,
                            "taskId": task_id,
                            "sku": row.sku,
                            "quantity": row.quantity,
                            "price": row.price,
                            "currency": row.currency,
                        },
                        sort_keys=True,
                    ),
                    shop_id,
                    ebay_id,
                ),
            )
            imported += 1
    return ActiveInventoryBaselineResult(
        task_id=task_id,
        reported=len(rows),
        imported=imported,
        unsupported=unsupported,
        unmatched=len(set(by_id) - matched_ids),
    )


def _extract_xml(content: bytes) -> bytes:
    if not content:
        raise EbayApiError("eBay active inventory report is empty")
    if not zipfile.is_zipfile(io.BytesIO(content)):
        return content
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        names = [name for name in archive.namelist() if name.lower().endswith(".xml")]
        if not names:
            raise EbayApiError("eBay active inventory report ZIP contains no XML file")
        return archive.read(names[0])


def _text(parent, name: str) -> str:
    node = parent.find(f"{{*}}{name}")
    return (node.text or "").strip() if node is not None else ""
