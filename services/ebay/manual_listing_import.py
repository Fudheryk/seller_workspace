from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

import csv
import io
import json
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.discovered_listings import (
    DiscoveredListingObservation,
    upsert_discovered_listing,
)

MAX_IMPORT_BYTES = 5 * 1024 * 1024
MAX_IMPORT_ROWS = 10_000
MARKETPLACE_SITES = {
    "EBAY_FR": {"FR"},
    "EBAY_DE": {"DE"},
    "EBAY_GB": {"GB", "UK"},
    "EBAY_US": {"US", "COM"},
}
REQUIRED_HEADERS = {
    "Item number",
    "Title",
    "Variation details",
    "Custom label (SKU)",
    "Available quantity",
    "Format",
    "Currency",
    "Start price",
    "Current price",
    "Listing site",
}


class ManualListingImportError(ValueError):
    pass


@dataclass(frozen=True)
class ManualEbayListing:
    ebay_id: str
    title: str
    custom_label: str
    available_quantity: int
    listing_format: str
    currency: str
    start_price: str | None
    current_price: str | None
    listing_site: str
    category_name: str
    category_id: str
    raw: dict[str, str]


@dataclass(frozen=True)
class ManualListingImportResult:
    shop_id: int
    marketplace_id: str
    imported: int
    inserted: int
    updated: int
    linked: int
    unlinked: int


def initialize_manual_listing_import_table(database: str | Path = DATABASE) -> None:
    with connect_database(database) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS ebayManualListings (
                shopId INTEGER NOT NULL,
                marketplaceId TEXT NOT NULL,
                ebayId TEXT NOT NULL,
                title TEXT NOT NULL,
                customLabel TEXT,
                availableQuantity INTEGER NOT NULL,
                listingFormat TEXT,
                currency TEXT,
                startPrice TEXT,
                currentPrice TEXT,
                listingSite TEXT NOT NULL,
                categoryName TEXT,
                categoryId TEXT,
                rawJson TEXT NOT NULL,
                productId INTEGER,
                linkStatus TEXT NOT NULL DEFAULT 'unlinked'
                    CHECK(linkStatus IN ('linked', 'unlinked')),
                importedAt INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
                updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
                PRIMARY KEY(shopId, marketplaceId, ebayId),
                FOREIGN KEY(shopId) REFERENCES shops(id)
            );
            CREATE INDEX IF NOT EXISTS idx_ebayManualListings_shop
                ON ebayManualListings(shopId, marketplaceId, updated);
            """
        )


def parse_seller_hub_csv(content: bytes, marketplace_id: str) -> list[ManualEbayListing]:
    if not content:
        raise ManualListingImportError("the Seller Hub CSV file is empty")
    if len(content) > MAX_IMPORT_BYTES:
        raise ManualListingImportError("the Seller Hub CSV file exceeds 5 MiB")
    marketplace = str(marketplace_id).strip().upper()
    expected_sites = MARKETPLACE_SITES.get(marketplace)
    if expected_sites is None:
        raise ManualListingImportError("unsupported marketplaceId")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ManualListingImportError("the Seller Hub CSV must be UTF-8 encoded") from exc
    reader = csv.DictReader(io.StringIO(text), delimiter=";", quotechar='"')
    headers = set(reader.fieldnames or ())
    missing = sorted(REQUIRED_HEADERS - headers)
    if missing:
        raise ManualListingImportError(f"missing Seller Hub CSV headers: {', '.join(missing)}")
    listings = []
    seen = set()
    for line_number, row in enumerate(reader, start=2):
        if line_number > MAX_IMPORT_ROWS + 1:
            raise ManualListingImportError(f"the import exceeds {MAX_IMPORT_ROWS} rows")
        normalized = {str(key): str(value or "").strip() for key, value in row.items() if key}
        ebay_id = normalized["Item number"]
        if not ebay_id.isdigit():
            raise ManualListingImportError(f"line {line_number}: Item number must be numeric")
        if ebay_id in seen:
            raise ManualListingImportError(f"line {line_number}: duplicate Item number {ebay_id}")
        seen.add(ebay_id)
        site = normalized["Listing site"].upper()
        if site not in expected_sites:
            raise ManualListingImportError(
                f"line {line_number}: Listing site {site or '(empty)'} does not belong to {marketplace}"
            )
        if normalized["Variation details"]:
            raise ManualListingImportError(
                f"line {line_number}: variation listings are not supported yet"
            )
        try:
            quantity = int(normalized["Available quantity"])
        except ValueError as exc:
            raise ManualListingImportError(
                f"line {line_number}: Available quantity must be an integer"
            ) from exc
        if quantity < 0:
            raise ManualListingImportError(
                f"line {line_number}: Available quantity cannot be negative"
            )
        listings.append(
            ManualEbayListing(
                ebay_id=ebay_id,
                title=normalized["Title"],
                custom_label=normalized["Custom label (SKU)"],
                available_quantity=quantity,
                listing_format=normalized["Format"],
                currency=normalized["Currency"],
                start_price=_decimal_text(normalized["Start price"], line_number, "Start price"),
                current_price=_decimal_text(normalized["Current price"], line_number, "Current price"),
                listing_site=site,
                category_name=normalized.get("eBay category 1 name", ""),
                category_id=normalized.get("eBay category 1 number", ""),
                raw=normalized,
            )
        )
    if not listings:
        raise ManualListingImportError("the Seller Hub CSV contains no listing")
    return listings


def import_seller_hub_listings(
    shop_id: int,
    marketplace_id: str,
    content: bytes,
    *,
    database: str | Path = DATABASE,
) -> ManualListingImportResult:
    listings = parse_seller_hub_csv(content, marketplace_id)
    initialize_manual_listing_import_table(database)
    inserted = updated = linked = 0
    with connect_database(database) as conn:
        discovered_observations = []
        for listing in listings:
            existing = conn.execute(
                "SELECT 1 FROM ebayManualListings WHERE shopId=? AND marketplaceId=? AND ebayId=?",
                (shop_id, marketplace_id, listing.ebay_id),
            ).fetchone()
            product_id = _existing_product_id(conn, shop_id, listing.ebay_id)
            link_status = "linked" if product_id is not None else "unlinked"
            linked += product_id is not None
            values = asdict(listing)
            conn.execute(
                """
                INSERT INTO ebayManualListings (
                    shopId, marketplaceId, ebayId, title, customLabel,
                    availableQuantity, listingFormat, currency, startPrice,
                    currentPrice, listingSite, categoryName, categoryId, rawJson,
                    productId, linkStatus
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(shopId, marketplaceId, ebayId) DO UPDATE SET
                    title=excluded.title, customLabel=excluded.customLabel,
                    availableQuantity=excluded.availableQuantity,
                    listingFormat=excluded.listingFormat, currency=excluded.currency,
                    startPrice=excluded.startPrice, currentPrice=excluded.currentPrice,
                    listingSite=excluded.listingSite, categoryName=excluded.categoryName,
                    categoryId=excluded.categoryId, rawJson=excluded.rawJson,
                    productId=excluded.productId, linkStatus=excluded.linkStatus,
                    importedAt=strftime('%s', 'now'), updated=strftime('%s', 'now')
                """,
                (
                    shop_id, marketplace_id, listing.ebay_id, listing.title,
                    listing.custom_label, listing.available_quantity,
                    listing.listing_format, listing.currency, listing.start_price,
                    listing.current_price, listing.listing_site,
                    listing.category_name, listing.category_id,
                    json.dumps(values["raw"], ensure_ascii=False, sort_keys=True),
                    product_id, link_status,
                ),
            )
            if existing:
                updated += 1
            else:
                inserted += 1
            discovered_observations.append(
                DiscoveredListingObservation(
                    shop_id=shop_id,
                    marketplace_id=marketplace_id,
                    ebay_id=listing.ebay_id,
                    channel="seller_hub_csv",
                    title=listing.title,
                    sku=listing.custom_label,
                    available_quantity=listing.available_quantity,
                    listing_format=listing.listing_format,
                    currency=listing.currency,
                    current_price=listing.current_price,
                    category_name=listing.category_name,
                    category_id=listing.category_id,
                    product_id=product_id,
                    remote_state="active",
                    raw=listing.raw,
                )
            )
    for observation in discovered_observations:
        upsert_discovered_listing(observation, database=database)
    return ManualListingImportResult(
        shop_id, marketplace_id, len(listings), inserted, updated,
        linked, len(listings) - linked,
    )


def list_manual_shop_listings(
    shop_id: int, *, database: str | Path = DATABASE, limit: int = 200
) -> list[dict]:
    initialize_manual_listing_import_table(database)
    with connect_database(database) as conn:
        rows = conn.execute(
            """
            SELECT marketplaceId, ebayId, title, customLabel, availableQuantity,
                   currency, currentPrice, listingSite, categoryName, categoryId,
                   productId, linkStatus, importedAt
            FROM ebayManualListings WHERE shopId=?
            ORDER BY updated DESC, ebayId DESC LIMIT ?
            """,
            (shop_id, limit),
        ).fetchall()
    return [
        {
            "marketplaceId": row[0], "ebayId": row[1], "title": row[2],
            "customLabel": row[3] or "", "availableQuantity": row[4],
            "currency": row[5] or "", "currentPrice": row[6],
            "listingSite": row[7], "categoryName": row[8] or "",
            "categoryId": row[9] or "", "productId": row[10],
            "linkStatus": row[11], "importedAt": row[12],
        }
        for row in rows
    ]


def _existing_product_id(conn, shop_id: int, ebay_id: str) -> int | None:
    try:
        row = conn.execute(
            "SELECT productId FROM listings WHERE shopId=? AND CAST(ebayId AS TEXT)=? LIMIT 1",
            (shop_id, ebay_id),
        ).fetchone()
    except sqlite3.OperationalError:
        return None
    return int(row[0]) if row and row[0] is not None else None


def _decimal_text(value: str, line_number: int, field: str) -> str | None:
    if not value:
        return None
    try:
        parsed = Decimal(value.replace(",", "."))
    except InvalidOperation as exc:
        raise ManualListingImportError(f"line {line_number}: {field} must be numeric") from exc
    if parsed < 0:
        raise ManualListingImportError(f"line {line_number}: {field} cannot be negative")
    return format(parsed, "f")
