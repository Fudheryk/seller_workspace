from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

import re
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.listing.models import (
    AspectDefinition,
    AspectProposal,
    ListingContractError,
    ListingPreparationRequest,
    ListingProposal,
)
from projects.seller_workspace.services.ebay.listing.schema import initialize_listing_compliance_schema
from projects.seller_workspace.services.ebay.listing.aspect_resolution import (
    AspectResolution,
    find_concept_aspect,
    get_concept_aliases,
)

WARRANTY_UNITS = frozenset({"MONTH", "YEAR"})


@dataclass(frozen=True)
class ListingCompliance:
    shop_id: int
    ebay_id: str
    marketplace_id: str
    warranty_duration: int | None = None
    warranty_unit: str | None = None
    warranty_source: str = "none"
    warranty_aspect_name: str | None = None
    warranty_ebay_value: str | None = None
    location_applied_at: int | None = None
    warranty_applied_at: int | None = None
    compliance_applied_at: int | None = None
    last_error: str | None = None

    def to_dict(self, *, managed: bool = False) -> dict:
        source = "vevor" if managed else self.warranty_source
        duration = 1 if managed else self.warranty_duration
        unit = "YEAR" if managed else self.warranty_unit
        return {
            "marketplaceId": self.marketplace_id,
            "warrantyDuration": duration,
            "warrantyUnit": unit,
            "warrantySource": source,
            "warrantyManaged": managed,
            "warrantyAspectName": self.warranty_aspect_name,
            "warrantyEbayValue": self.warranty_ebay_value,
            "locationAppliedAt": self.location_applied_at,
            "warrantyAppliedAt": self.warranty_applied_at,
            "complianceAppliedAt": self.compliance_applied_at,
            "lastError": self.last_error,
        }


def empty_compliance(shop_id: int, ebay_id: str, marketplace_id: str) -> ListingCompliance:
    return ListingCompliance(shop_id, str(ebay_id), str(marketplace_id).strip().upper())


def get_listing_compliance(shop_id: int, ebay_id: str, *, database: str | Path = DATABASE) -> ListingCompliance | None:
    try:
        with connect_database(database) as conn:
            row = conn.execute(
                """SELECT shopId, ebayId, marketplaceId, warrantyDuration, warrantyUnit,
                          warrantySource, warrantyAspectName, warrantyEbayValue,
                          locationAppliedAt, warrantyAppliedAt, complianceAppliedAt, lastError
                   FROM ebayListingCompliance WHERE shopId=? AND ebayId=?""",
                (int(shop_id), str(ebay_id)),
            ).fetchone()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc).lower():
            return None
        raise
    return ListingCompliance(*row) if row else None


def list_listing_compliance(shop_id: int, ebay_ids, *, database: str | Path = DATABASE) -> dict[str, ListingCompliance]:
    ids = sorted({str(value) for value in ebay_ids if str(value)})
    if not ids:
        return {}
    placeholders = ",".join("?" for _ in ids)
    try:
        with connect_database(database) as conn:
            rows = conn.execute(
                f"""SELECT shopId, ebayId, marketplaceId, warrantyDuration, warrantyUnit,
                           warrantySource, warrantyAspectName, warrantyEbayValue,
                           locationAppliedAt, warrantyAppliedAt, complianceAppliedAt, lastError
                    FROM ebayListingCompliance
                    WHERE shopId=? AND ebayId IN ({placeholders})""",
                (int(shop_id), *ids),
            ).fetchall()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc).lower():
            return {}
        raise
    return {str(row[1]): ListingCompliance(*row) for row in rows}


def save_manual_warranty(shop_id: int, ebay_id: str, marketplace_id: str, duration: object, unit: object,
                         *, database: str | Path = DATABASE) -> ListingCompliance:
    if isinstance(duration, bool):
        raise ListingContractError("warranty duration must be a positive integer")
    try:
        normalized_duration = int(duration)
    except (TypeError, ValueError) as exc:
        raise ListingContractError("warranty duration must be a positive integer") from exc
    normalized_unit = str(unit or "").strip().upper()
    if normalized_duration <= 0 or normalized_duration > 120:
        raise ListingContractError("warranty duration must be between 1 and 120")
    if normalized_unit not in WARRANTY_UNITS:
        raise ListingContractError("warranty unit must be MONTH or YEAR")
    initialize_listing_compliance_schema(database=database)
    with connect_database(database) as conn:
        conn.execute(
            """INSERT INTO ebayListingCompliance
                   (shopId, ebayId, marketplaceId, warrantyDuration, warrantyUnit, warrantySource)
               VALUES (?, ?, ?, ?, ?, 'manual')
               ON CONFLICT(shopId, ebayId) DO UPDATE SET
                   marketplaceId=excluded.marketplaceId,
                   warrantyDuration=excluded.warrantyDuration,
                   warrantyUnit=excluded.warrantyUnit,
                   warrantySource='manual', warrantyAppliedAt=NULL,
                   complianceAppliedAt=NULL, lastError=NULL,
                   updated=strftime('%s', 'now')""",
            (int(shop_id), str(ebay_id), str(marketplace_id).strip().upper(), normalized_duration, normalized_unit),
        )
    return get_listing_compliance(shop_id, ebay_id, database=database)


def record_compliance_applied(shop_id: int, ebay_id: str, marketplace_id: str, *,
                              duration: int | None, unit: str | None, source: str,
                              aspect_name: str | None = None, ebay_value: str | None = None,
                              location_applied: bool = False, warranty_applied: bool = False,
                              warranty_skipped: bool = False,
                              error: str | None = None, database: str | Path = DATABASE,
                              now: int | None = None) -> ListingCompliance:
    initialize_listing_compliance_schema(database=database)
    stamp = int(time.time()) if now is None else int(now)
    current = get_listing_compliance(shop_id, ebay_id, database=database)
    location_at = stamp if location_applied else (current.location_applied_at if current else None)
    warranty_at = stamp if warranty_applied else (current.warranty_applied_at if current else None)
    warranty_complete = source == "none" or warranty_at is not None or warranty_skipped
    complete_at = stamp if location_at and warranty_complete and not error else None
    with connect_database(database) as conn:
        conn.execute(
            """INSERT INTO ebayListingCompliance
                   (shopId, ebayId, marketplaceId, warrantyDuration, warrantyUnit, warrantySource,
                    warrantyAspectName, warrantyEbayValue, locationAppliedAt, warrantyAppliedAt,
                    complianceAppliedAt, lastError)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(shopId, ebayId) DO UPDATE SET
                   marketplaceId=excluded.marketplaceId, warrantyDuration=excluded.warrantyDuration,
                   warrantyUnit=excluded.warrantyUnit, warrantySource=excluded.warrantySource,
                   warrantyAspectName=excluded.warrantyAspectName,
                   warrantyEbayValue=excluded.warrantyEbayValue,
                   locationAppliedAt=excluded.locationAppliedAt,
                   warrantyAppliedAt=excluded.warrantyAppliedAt,
                   complianceAppliedAt=excluded.complianceAppliedAt,
                   lastError=excluded.lastError, updated=strftime('%s', 'now')""",
            (int(shop_id), str(ebay_id), str(marketplace_id).upper(), duration, unit, source,
             aspect_name, ebay_value, location_at, warranty_at, complete_at, str(error)[:1000] if error else None),
        )
    return get_listing_compliance(shop_id, ebay_id, database=database)


def is_vevor(value: object) -> bool:
    return "vevor" in _fold(value).split()


def find_warranty_aspect(
    marketplace_id: str,
    definitions: tuple[AspectDefinition, ...],
    *,
    database: str | Path = DATABASE,
) -> AspectDefinition | None:
    return find_concept_aspect(
        "manufacturer_warranty", marketplace_id, definitions, database=database
    )


def warranty_from_inventory_payload(
    marketplace_id: str,
    payload: dict,
    *,
    database: str | Path = DATABASE,
) -> tuple[str, str] | None:
    aliases = {
        _fold(value)
        for value in get_concept_aliases(
            "manufacturer_warranty", marketplace_id, database=database
        )
    }
    aspects = ((payload.get("product") or {}).get("aspects") or {}) if isinstance(payload, dict) else {}
    if not isinstance(aspects, dict):
        return None
    for name, values in aspects.items():
        if _fold(name) not in aliases:
            continue
        if isinstance(values, list) and values and str(values[0]).strip():
            return str(name), str(values[0])
        if isinstance(values, str) and values.strip():
            return str(name), values
    return None


def resolve_warranty_value(marketplace_id: str, definition: AspectDefinition, duration: int, unit: str) -> str:
    candidates = _localized_values(str(marketplace_id).upper(), int(duration), str(unit).upper())
    if definition.allowed_values:
        folded = {_fold(value): value for value in definition.allowed_values}
        for candidate in candidates:
            if _fold(candidate) in folded:
                return folded[_fold(candidate)]
        target_months = duration * (12 if unit == "YEAR" else 1)
        for allowed in definition.allowed_values:
            parsed = _duration_months(allowed)
            if parsed == target_months:
                return allowed
        raise ListingContractError(
            f"eBay does not offer an accepted {duration} {unit.lower()} manufacturer warranty value"
        )
    return candidates[0]


def resolve_warranty_aspect(
    marketplace_id: str,
    definitions: tuple[AspectDefinition, ...],
    duration: int,
    unit: str,
    *,
    database: str | Path = DATABASE,
) -> AspectResolution:
    """Resolve the warranty concept without turning optional gaps into failures."""

    candidates = _localized_values(
        str(marketplace_id).upper(), int(duration), str(unit).upper()
    )
    definition = find_warranty_aspect(
        marketplace_id, definitions, database=database
    )
    if definition is None:
        available = ", ".join(item.name for item in definitions[:10])
        return AspectResolution(
            "manufacturer_warranty", None, candidates[0], None, "aspect_absent",
            (
                f"no configured warranty alias matched Taxonomy aspects: {available}"
                if available else "category exposes no manufacturer warranty aspect"
            ),
        )
    try:
        value = resolve_warranty_value(
            marketplace_id, definition, int(duration), str(unit).upper()
        )
    except ListingContractError as exc:
        return AspectResolution(
            "manufacturer_warranty",
            definition,
            candidates[0],
            None,
            "required_missing" if definition.required else "value_mismatch",
            str(exc),
        )
    return AspectResolution(
        "manufacturer_warranty", definition, candidates[0], value, "resolved"
    )


def apply_vevor_warranty(proposal: ListingProposal, request: ListingPreparationRequest) -> ListingProposal:
    """Force VEVOR's managed one-year warranty using the current Taxonomy metadata."""

    if not is_vevor(request.source.source_type):
        return proposal
    definition = find_warranty_aspect(request.marketplace_id, request.aspects)
    if definition is None:
        return proposal
    try:
        value = resolve_warranty_value(request.marketplace_id, definition, 1, "YEAR")
    except ListingContractError:
        if definition.required:
            raise
        return proposal
    replacement = AspectProposal(definition.name, value, "VEVOR managed manufacturer warranty")
    aspects = [aspect for aspect in proposal.aspects if aspect.name != definition.name]
    aspects.append(replacement)
    return ListingProposal(
        title=proposal.title,
        description=proposal.description,
        aspects=tuple(aspects),
        images=proposal.images,
        primary_image=proposal.primary_image,
    )


def _localized_values(marketplace_id: str, duration: int, unit: str) -> tuple[str, ...]:
    if unit not in WARRANTY_UNITS or duration <= 0:
        raise ListingContractError("invalid manufacturer warranty duration")
    labels = {
        "EBAY_FR": {"YEAR": ("an", "ans"), "MONTH": ("mois", "mois")},
        "EBAY_DE": {"YEAR": ("Jahr", "Jahre"), "MONTH": ("Monat", "Monate")},
        "EBAY_GB": {"YEAR": ("Year", "Years"), "MONTH": ("Month", "Months")},
        "EBAY_US": {"YEAR": ("Year", "Years"), "MONTH": ("Month", "Months")},
    }.get(marketplace_id, {"YEAR": ("Year", "Years"), "MONTH": ("Month", "Months")})
    singular, plural = labels[unit]
    primary = f"{duration} {singular if duration == 1 else plural}"
    if unit == "YEAR":
        months = duration * 12
        month_singular, month_plural = labels["MONTH"]
        return primary, f"{months} {month_singular if months == 1 else month_plural}"
    return (primary,)


def _duration_months(value: object) -> int | None:
    folded = _fold(value)
    match = re.search(r"\b(\d{1,3})\b", folded)
    if not match:
        return None
    number = int(match.group(1))
    if any(token in folded for token in ("year", "jahr", " an", "ans")):
        return number * 12
    if any(token in folded for token in ("month", "monat", "mois")):
        return number
    return None


def _fold(value: object) -> str:
    text = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode("ascii")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text.casefold()).split())
