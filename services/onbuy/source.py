from __future__ import annotations

import json
import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, connect_database

_VEVOR_ID = re.compile(r"(?:^|-)p_(\d{6,})(?:\.html)?/?$", re.IGNORECASE)
_PLACEHOLDERS = frozenset(
    {"", "n/a", "na", "none", "unknown", "undefined", "does not apply", "nicht zutreffend"}
)
_GTIN_KEYS = frozenset({"gtin", "gtin8", "gtin12", "gtin13", "gtin14", "ean", "upc", "barcode"})
_MPN_KEYS = frozenset({"mpn", "manufacturer part number", "manufacturerpartnumber"})
_BRAND_KEYS = frozenset({"brand", "manufacturer", "manufacturer name"})


@dataclass(frozen=True)
class SourceIdentity:
    gtin: str | None
    mpn: str | None
    brand: str | None
    method: str
    review_required: bool
    evidence: dict


def valid_gtin(value: object) -> str | None:
    digits = re.sub(r"\D", "", str(value or ""))
    if len(digits) not in {8, 12, 13, 14}:
        return None
    total = 0
    for index, digit in enumerate(reversed(digits[:-1])):
        total += int(digit) * (3 if index % 2 == 0 else 1)
    check = (10 - total % 10) % 10
    return digits if check == int(digits[-1]) else None


def source_identity(facts: dict) -> SourceIdentity:
    flattened = _flatten_facts(facts)
    gtins = []
    for key, values in flattened.items():
        if _normalize_key(key) not in _GTIN_KEYS:
            continue
        for value in values:
            gtin = valid_gtin(value)
            if gtin and gtin not in gtins:
                gtins.append(gtin)
    if len(gtins) == 1:
        return SourceIdentity(
            gtins[0], None, None, "gtin", False, {"gtin": gtins[0], "source": "captured_supplier_facts"}
        )
    if len(gtins) > 1:
        return SourceIdentity(
            None, None, None, "ambiguous_gtin", True, {"candidates": gtins}
        )
    mpn = _first_fact(flattened, _MPN_KEYS)
    brand = _first_fact(flattened, _BRAND_KEYS)
    if _usable(mpn) and _usable(brand):
        return SourceIdentity(
            None, str(mpn).strip(), str(brand).strip(), "mpn_brand", False,
            {"mpn": str(mpn).strip(), "brand": str(brand).strip(), "source": "captured_supplier_facts"},
        )
    return SourceIdentity(
        None, str(mpn).strip() if _usable(mpn) else None,
        str(brand).strip() if _usable(brand) else None,
        "manual_review", True,
        {"reason": "VERIFIED_GTIN_OR_BRAND_MPN_REQUIRED"},
    )


def list_vevor_products_for_shop(
    shop_id: int,
    *,
    search: str = "",
    catalog_status: str = "all",
    market_code: str = "gb",
    limit: int = 25,
    offset: int = 0,
    database: str | Path = DATABASE,
) -> tuple[list[dict], int]:
    normalized_search = str(search or "").strip()
    parameters: list[object] = [int(shop_id), int(shop_id), int(shop_id), market_code.lower()]
    search_clause = ""
    if normalized_search:
        search_clause = "AND (p.title LIKE ? OR p.reference LIKE ? OR CAST(p.id AS TEXT)=?)"
        like = f"%{normalized_search}%"
        parameters.extend((like, like, normalized_search))
    status_clause = ""
    if catalog_status == "unverified":
        status_clause = "AND (catalogMatch.id IS NULL OR catalogMatch.status='unverified')"
    elif catalog_status != "all":
        status_clause = "AND catalogMatch.status=?"
        parameters.append(catalog_status)
    base = f"""
        WITH relevant(productId) AS (
            SELECT DISTINCT productId FROM listings WHERE shopId=?
            UNION
            SELECT DISTINCT productId FROM marketplaceSellerListings WHERE shopId=?
        )
        SELECT p.id, p.reference, p.url, p.title, p.price, p.quantity, p.online,
               p.updated, country.code, country.label
        FROM relevant
        JOIN products p ON p.id=relevant.productId
        JOIN providers provider ON provider.id=p.providerId
        LEFT JOIN countries country ON country.id=p.countryId
        LEFT JOIN marketplaceCatalogMatches catalogMatch
          ON catalogMatch.shopId=? AND catalogMatch.productId=p.id
         AND catalogMatch.marketplace='ONBUY' AND catalogMatch.marketCode=?
        WHERE UPPER(provider.label)='VEVOR' {search_clause} {status_clause}
    """
    with connect_database(database) as conn:
        total = int(conn.execute(f"SELECT COUNT(*) FROM ({base})", parameters).fetchone()[0])
        rows = conn.execute(
            f"{base} ORDER BY p.updated DESC, p.id DESC LIMIT ? OFFSET ?",
            (*parameters, max(1, min(int(limit), 200)), max(0, int(offset))),
        ).fetchall()
        tables = {
            str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        captures = _load_captures(conn, rows) if "ebaySourceCaptures" in tables else {}
    products = []
    for row in rows:
        product_id, reference, url, title, price, quantity, online, updated, country_code, country_label = row
        source_id = _source_id(url)
        capture = captures.get(source_id, {})
        facts = capture.get("facts") if isinstance(capture.get("facts"), dict) else {}
        identity = source_identity(facts)
        products.append(
            {
                "productId": int(product_id),
                "reference": str(reference or ""),
                "sourceId": source_id,
                "sourceUrl": str(url or ""),
                "title": str(title or ""),
                "supplierPrice": str(price) if price is not None else None,
                "supplierCurrency": _currency_for_country(country_code),
                "supplierAvailable": bool(online),
                "supplierQuantitySignal": int(quantity or 0),
                "quantityReliable": False,
                "sourceCountry": str(country_code or ""),
                "sourceCountryLabel": str(country_label or ""),
                "sourceUpdatedAt": int(updated or 0),
                "gtin": identity.gtin,
                "mpn": identity.mpn,
                "brand": identity.brand,
                "identityMethod": identity.method,
                "identityReviewRequired": identity.review_required,
                "identityEvidence": identity.evidence,
            }
        )
    return products, total


def get_vevor_product_for_shop(
    shop_id: int, product_id: int, *, database: str | Path = DATABASE
) -> dict | None:
    products, _ = list_vevor_products_for_shop(
        shop_id, search=str(int(product_id)), limit=200, database=database
    )
    return next((item for item in products if item["productId"] == int(product_id)), None)


def _source_id(url: object) -> str:
    path = str(url or "").split("?", 1)[0].rstrip("/")
    match = _VEVOR_ID.search(path)
    return match.group(1) if match else ""


def _load_captures(conn, rows) -> dict[str, dict]:
    source_ids = tuple(dict.fromkeys(filter(None, (_source_id(row[2]) for row in rows))))
    if not source_ids:
        return {}
    placeholders = ",".join("?" for _ in source_ids)
    values = conn.execute(
        f"""
        SELECT capture.sourceId, capture.rawPayloadJson
        FROM ebaySourceCaptures capture
        JOIN (
            SELECT sourceId, MAX(id) AS latestId
            FROM ebaySourceCaptures
            WHERE sourceType='vevor' AND sourceId IN ({placeholders})
            GROUP BY sourceId
        ) latest ON latest.latestId=capture.id
        """,
        source_ids,
    ).fetchall()
    result = {}
    for source_id, raw in values:
        try:
            payload = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            payload = {}
        result[str(source_id)] = payload if isinstance(payload, dict) else {}
    return result


def _flatten_facts(value: object, prefix: str = "") -> dict[str, list[object]]:
    result: dict[str, list[object]] = {}
    if not isinstance(value, dict):
        return result
    for key, item in value.items():
        label = str(key)
        if isinstance(item, dict):
            nested = _flatten_facts(item, label)
            for nested_key, nested_values in nested.items():
                result.setdefault(nested_key, []).extend(nested_values)
        elif isinstance(item, (list, tuple)):
            result.setdefault(label, []).extend(item)
        else:
            result.setdefault(label, []).append(item)
    return result


def _normalize_key(value: object) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").strip().casefold()).strip()


def _first_fact(facts: dict[str, list[object]], keys: frozenset[str]):
    normalized_keys = {_normalize_key(key) for key in keys}
    for key, values in facts.items():
        if _normalize_key(key) in normalized_keys:
            for value in values:
                if _usable(value):
                    return value
    return None


def _usable(value: object) -> bool:
    return str(value or "").strip().casefold() not in _PLACEHOLDERS


def _currency_for_country(country_code: object) -> str:
    code = str(country_code or "").lower()
    if code in {"uk", "gb"}:
        return "GBP"
    if code in {"fr", "de"}:
        return "EUR"
    if code in {"com", "us"}:
        return "USD"
    return ""
