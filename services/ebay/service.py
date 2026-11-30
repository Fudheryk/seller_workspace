from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import json
import time

from projects.seller_workspace.core.database import DATABASE, connect_database, sqlite3
from projects.seller_workspace.services.ebay.accounts import (
    finish_sync_run,
    get_shop_connection,
    get_valid_access_token,
    is_shop_api_enabled,
    start_sync_run,
)
from projects.seller_workspace.services.ebay.api_cutover import (
    enforce_api_cutover_pilot,
    get_api_cutover_pilot,
    mark_cutover_pilot_submitted,
)
from projects.seller_workspace.services.ebay.client import (
    EbayClient,
    EbayConfigurationError,
    EbayListingUpdate,
    EbayUpdateResult,
)
from projects.seller_workspace.services.ebay.config import load_ebay_config
from projects.seller_workspace.services.ebay.inventory_client import EbayInventoryClient, EbayInventoryRequestError
from projects.seller_workspace.services.ebay.listing.item_draft import marketplace_currency
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing.item_location import (
    ensure_marketplace_item_location,
    get_marketplace_item_location,
)
from projects.seller_workspace.services.ebay.listing.compliance import (
    empty_compliance,
    get_listing_compliance,
    is_vevor,
    record_compliance_applied,
    resolve_warranty_aspect,
)
from projects.seller_workspace.services.ebay.listing.aspect_resolution import record_aspect_resolution
from projects.seller_workspace.services.ebay.taxonomy.client import EbayTaxonomyClient
from projects.seller_workspace.services.ebay.taxonomy.repository import TaxonomyRepository
from projects.seller_workspace.services.ebay.taxonomy.resolver import LazyTaxonomyResolver
from projects.seller_workspace.services.ebay.listing_economics import (
    advertising_rate_drift,
    get_listing_advertising_rates,
    get_marketplace_profit_settings,
    get_shop_profit_settings,
    minimum_selling_price,
    normalize_percentage,
    save_listing_advertising_rate,
    shop_advertising_rate,
)
from projects.seller_workspace.services.ebay.listing_protection import (
    POLICY_VIOLATION,
    assert_listings_writable,
    get_blocked_listing_ids,
    protect_listing,
)
from projects.seller_workspace.services.ebay.listing_history import archive_listing
from projects.seller_workspace.services.ebay.discovered_listings import (
    resolve_discovered_listing_category_id,
)
from projects.seller_workspace.services.ebay.listing_routes import (
    EbayListingRoute,
    get_listing_routes,
    save_inventory_listing_route,
)
from projects.seller_workspace.services.ebay.listing.seller_config import get_seller_marketplace_config
from projects.seller_workspace.services.ebay.sync_state import (
    SyncIntent,
    filter_changed_listing_rows,
    record_listing_sync_success,
)
from projects.seller_workspace.services.ebay.selling_limit import (
    assert_listing_updates_within_selling_limit,
    selling_limit_guard_is_initialized,
)

EBAY_SITE_IDS = {
    "ebay.com": 0,
    "ebay.com.au": 15,
    "ebay.co.uk": 3,
    "ebay.de": 77,
    "ebay.fr": 71,
}

EBAY_MARKETPLACE_IDS = {
    "ebay.com": "EBAY_US",
    "ebay.com.au": "EBAY_AU",
    "ebay.co.uk": "EBAY_GB",
    "ebay.de": "EBAY_DE",
    "ebay.fr": "EBAY_FR",
}

EBAY_MARKETPLACE_SITE_IDS = {
    marketplace_id: EBAY_SITE_IDS[domain] for domain, marketplace_id in EBAY_MARKETPLACE_IDS.items()
}

# Start with VEVOR Germany. Adding EBAY_FR here later enables the same routine
# with the policies configured for that marketplace and seller account.
VEVOR_POLICY_COMPLIANCE_MARKETPLACES = frozenset({"EBAY_DE"})
COMPLIANCE_REFRESH_SECONDS = 24 * 60 * 60


def _get_shop_ebay_domain(shop_id: int) -> str:
    with connect_database(DATABASE) as conn:
        row = conn.execute(
            """
            SELECT p.domain
            FROM shops s
            JOIN platforms p ON p.id = s.platformId
            WHERE s.id = ?
            """,
            (shop_id,),
        ).fetchone()
    domain = row[0].lower() if row and row[0] else ""
    if domain not in EBAY_SITE_IDS:
        raise EbayConfigurationError(
            f"Shop {shop_id} is not attached to a supported eBay platform: {domain or 'unknown'}"
        )
    return domain


def get_shop_ebay_site_id(shop_id: int) -> int:
    return EBAY_SITE_IDS[_get_shop_ebay_domain(shop_id)]


def get_shop_ebay_marketplace(shop_id: int) -> str:
    return EBAY_MARKETPLACE_IDS[_get_shop_ebay_domain(shop_id)]


def get_ebay_marketplace_site_id(marketplace_id: str) -> int:
    """Return the Trading API site ID for the marketplace selected by the operator."""

    try:
        return EBAY_MARKETPLACE_SITE_IDS[marketplace_id]
    except KeyError as exc:
        raise EbayConfigurationError(f"Unsupported eBay marketplace: {marketplace_id}") from exc


def _config_for_shop(shop_id: int):
    return load_ebay_config(shop_id, get_shop_ebay_site_id(shop_id))


def is_ebay_api_configured(shop_id: int) -> bool:
    connection = get_shop_connection(shop_id)
    if connection:
        return is_shop_api_enabled(shop_id)
    try:
        return _config_for_shop(shop_id).can_authenticate
    except EbayConfigurationError:
        return False


def get_shop_ebay_update_mode(shop_id: int) -> str:
    connection = get_shop_connection(shop_id)
    if connection:
        return connection.update_mode
    return ""


def update_shop_listings(
    shop_id, rows, client=None, *, database=DATABASE, audit_source="automatic_sync"
) -> EbayUpdateResult:
    rows = enforce_api_cutover_pilot(shop_id, rows, database=database)
    assert_listings_writable(shop_id, (row[1] for row in rows), database=database)
    connection = None if client else get_shop_connection(shop_id, database=str(database))
    if connection:
        if not connection.enabled or connection.update_mode not in {"api", "both"}:
            raise EbayConfigurationError(f"eBay API updates are disabled for shop {shop_id}")
        if len(rows) > connection.max_updates_per_run:
            raise EbayConfigurationError(
                f"Shop {shop_id} requested {len(rows)} updates; safety limit is {connection.max_updates_per_run}"
            )
        ebay_client = None
    else:
        ebay_client = client or EbayClient(_config_for_shop(shop_id))
    updates = [EbayListingUpdate(item_id=str(row[1]), quantity=int(row[2]), price=Decimal(str(row[3]))) for row in rows]
    if connection and not connection.allow_zero_quantity and any(update.quantity == 0 for update in updates):
        raise EbayConfigurationError(f"Zero-quantity updates are disabled for shop {shop_id}")
    if not connection:
        return ebay_client.revise_inventory(updates)
    run_id = start_sync_run(
        shop_id,
        connection.account_id,
        connection.update_mode,
        len(updates),
        database=str(database),
        origin=audit_source,
    )
    try:
        result = _update_routed_listings(shop_id, updates, connection, database=database)
    except Exception as exc:
        metadata = []
        if getattr(exc, "status_code", None) is not None:
            metadata.append(f"status={exc.status_code}")
        if getattr(exc, "request_id", ""):
            metadata.append(f"requestId={exc.request_id}")
        if getattr(exc, "error_ids", ()):
            metadata.append(f"errorIds={','.join(exc.error_ids)}")
        metadata.append(f"attempts={getattr(exc, 'attempt_count', 1)}")
        summary = f"{type(exc).__name__}: {exc} ({', '.join(metadata)})"
        finish_sync_run(run_id, "failed", 0, len(updates), summary[:10000], database=str(database))
        raise
    failed_count = len(updates) - result.updated_count
    error_summary = None
    if failed_count and result.errors:
        error_summary = json.dumps(result.errors, ensure_ascii=False, sort_keys=True)[:10000]
    finish_sync_run(
        run_id,
        "completed",
        result.updated_count,
        failed_count,
        error_summary,
        database=str(database),
    )
    return result


def update_changed_shop_listings(
    shop_id: int,
    rows,
    client=None,
    *,
    database=DATABASE,
    progress_callback=None,
    audit_source="automatic_sync",
    sync_intent: SyncIntent | str = SyncIntent.AUTOMATIC,
) -> EbayUpdateResult:
    """Send only price/stock deltas and remember ItemIDs confirmed by eBay."""

    candidate_rows = list(rows or [])
    blocked_ids = get_blocked_listing_ids(shop_id, (row[1] for row in candidate_rows), database=database)
    blocked = set(blocked_ids)
    writable_rows = [row for row in candidate_rows if str(row[1]) not in blocked]
    changed_rows = filter_changed_listing_rows(
        shop_id,
        writable_rows,
        database=database,
        intent=sync_intent,
    )
    changed_rows, price_warnings = _apply_price_change_guard(shop_id, changed_rows, database=database)
    if changed_rows and selling_limit_guard_is_initialized(database):
        assert_listing_updates_within_selling_limit(shop_id, changed_rows, database=database)
    compliance_warnings: list[str] = []
    try:
        compliance_ids = _compliance_due_listing_ids(
            shop_id,
            [str(row[1]) for row in writable_rows],
            database=database,
        )
        location_calls = _apply_item_location_compliance(
            shop_id,
            compliance_ids,
            database=database,
            warnings=compliance_warnings,
        )
        location_calls += _apply_advertising_rate_compliance(
            shop_id,
            database=database,
            warnings=compliance_warnings,
        )
    except Exception as exc:
        # Item specifics and location are ancillary to commerce updates. A
        # Taxonomy or compliance outage must never postpone price and stock.
        location_calls = 0
        compliance_warnings.append(f"Compliance eBay différée : {exc}")
        try:
            from projects.seller_workspace.services.ebay.activity import record_activity_event

            record_activity_event(
                shop_id,
                "error",
                "compliance_sync_deferred",
                "Compliance eBay différée; prix et stock poursuivis",
                source="automatic_sync",
                outcome="warning",
                details={"error": str(exc)},
                database=database,
            )
        except Exception:
            pass
    skipped_warnings = compliance_warnings + [
        f"Skipped protected or unsupported eBay listing {ebay_id}" for ebay_id in blocked_ids
    ]
    skipped_warnings.extend(price_warnings)
    if not changed_rows:
        return EbayUpdateResult(warnings=skipped_warnings, calls=location_calls)
    batch_size = _shop_listing_update_limit(shop_id, database) or len(changed_rows)
    combined = EbayUpdateResult(warnings=list(skipped_warnings))
    batch_count = 0
    for offset in range(0, len(changed_rows), batch_size):
        batch = changed_rows[offset : offset + batch_size]
        batch_count += 1
        result = update_shop_listings(
            shop_id,
            batch,
            client=client,
            database=database,
            audit_source=audit_source,
        )
        combined.updated_item_ids.extend(result.updated_item_ids)
        combined.warnings.extend(result.warnings)
        combined.calls += result.calls
        combined.errors.update(result.errors)
        record_listing_sync_success(shop_id, batch, result.updated_item_ids, database=database)
        successful = {str(item_id) for item_id in result.updated_item_ids}
        for row in batch:
            if str(row[1]) not in successful:
                continue
            pilot = get_api_cutover_pilot(shop_id, database=database)
            if pilot and pilot.status == "pending" and pilot.ebay_id == str(row[1]):
                mark_cutover_pilot_submitted(shop_id, str(row[1]), int(row[2]), row[3], database=database)
        if callable(progress_callback):
            progress_callback(
                min(offset + len(batch), len(changed_rows)),
                len(changed_rows),
                combined,
            )
    if batch_count > 1:
        combined.warnings.insert(
            0,
            f"Sent {len(changed_rows)} listing update(s) in {batch_count} batches of at most {batch_size}",
        )
    combined.calls += location_calls
    return combined


def _apply_advertising_rate_compliance(
    shop_id: int,
    *,
    database=DATABASE,
    warnings: list[str] | None = None,
) -> int:
    """Rewrite promoted-listing bids that differ from the shop advertising rate."""

    drifted = advertising_rate_drift(shop_id, database=database)
    if not drifted:
        return 0
    try:
        connection = get_shop_connection(shop_id, database=str(database))
    except sqlite3.OperationalError:
        return 0
    if connection is None or not connection.enabled or connection.update_mode not in {"api", "both"}:
        return 0
    from projects.seller_workspace.services.ebay.listing.marketing_client import (
        EbayMarketingClient,
        align_promoted_listing_rate,
    )
    from projects.seller_workspace.services.ebay.performance_collection import record_listing_observation

    def token_provider(force_refresh=False):
        return get_valid_access_token(shop_id, force_refresh=force_refresh, database=str(database))

    client = EbayMarketingClient(token_provider)
    observed_at = int(time.time())
    calls = 0
    for ebay_id, marketplace_id in drifted:
        rate = shop_advertising_rate(shop_id, marketplace_id, database=database)
        if rate is None:
            continue
        formatted = format(rate, "f")
        try:
            calls += align_promoted_listing_rate(client, ebay_id, marketplace_id, formatted)
            save_listing_advertising_rate(shop_id, ebay_id, formatted, source="shop_settings", database=database)
            record_listing_observation(
                shop_id,
                ebay_id,
                {"ad_rate": formatted},
                observed_at=observed_at,
                source="shop_settings",
                database=database,
            )
        except Exception as exc:
            if warnings is not None:
                warnings.append(f"Listing {ebay_id}: taux publicitaire non réappliqué ({exc})")
    return calls


def apply_listing_advertising_rate(
    shop_id: int,
    ebay_id: str,
    *,
    advertising_rate: object | None = None,
    managed: bool = False,
    automation: bool = False,
    database=DATABASE,
) -> dict:
    """Apply one listing bid, either explicitly or from the shop policy."""

    item_id = str(ebay_id or "").strip()
    if shop_id <= 0 or not item_id.isdigit():
        raise ListingContractError("shop_id and numeric eBay Item ID are required")
    with connect_database(database) as conn:
        row = conn.execute(
            """SELECT marketplaceId, sku FROM ebayDiscoveredListings
               WHERE shopId=? AND ebayId=? AND remoteState='active'""",
            (int(shop_id), item_id),
        ).fetchone()
    if row is None:
        raise ListingContractError("active listing not found")
    marketplace_id, sku = str(row[0] or ""), str(row[1] or "")
    if managed and automation:
        raise ListingContractError("managed and automation modes are mutually exclusive")
    if managed:
        rate = shop_advertising_rate(shop_id, marketplace_id, database=database)
        if rate is None:
            raise ListingContractError("shop advertising rate is not configured")
        source = "shop_settings"
    else:
        rate = normalize_percentage(
            advertising_rate, "advertising rate", minimum=Decimal("2")
        )
        settings = get_marketplace_profit_settings(
            shop_id, marketplace_id, fallback_to_shop=True, database=database
        )
        maximum_rate = (
            settings.maximum_advertising_rate if settings is not None else Decimal("4")
        )
        if rate > maximum_rate:
            raise ListingContractError(
                f"advertising rate exceeds the {format(maximum_rate, 'f')}% marketplace guardrail"
            )
        source = "ads_automation" if automation else "listing_override"

    connection = get_shop_connection(shop_id, database=str(database))
    if connection is None or not connection.enabled or connection.update_mode not in {"api", "both"}:
        raise ListingContractError("eBay API writes are not enabled for this shop")

    from projects.seller_workspace.services.ebay.listing.marketing_client import (
        EbayMarketingClient,
        align_promoted_listing_rate,
    )
    from projects.seller_workspace.services.ebay.performance_collection import (
        record_listing_observation,
    )

    def token_provider(force_refresh=False):
        return get_valid_access_token(
            shop_id, force_refresh=force_refresh, database=str(database)
        )

    formatted = format(rate, "f")
    calls = align_promoted_listing_rate(
        EbayMarketingClient(token_provider),
        item_id,
        marketplace_id,
        formatted,
        sku=sku,
    )
    save_listing_advertising_rate(
        shop_id, item_id, formatted, source=source, database=database
    )
    record_listing_observation(
        shop_id,
        item_id,
        {"ad_rate": formatted},
        observed_at=int(time.time()),
        source=source,
        database=database,
    )
    return {
        "ebayId": item_id,
        "marketplaceId": marketplace_id,
        "mode": "managed" if managed else ("automatic" if automation else "custom"),
        "advertisingRate": formatted,
        "calls": calls,
    }


def _compliance_due_listing_ids(
    shop_id: int,
    ebay_ids,
    *,
    database=DATABASE,
    now: int | None = None,
) -> list[str]:
    """Return new/changed compliance, retrying failures no more than once per day."""

    item_ids = list(dict.fromkeys(str(value).strip() for value in ebay_ids if str(value).strip()))
    if not item_ids:
        return []
    current_time = int(time.time()) if now is None else int(now)
    cutoff = current_time - COMPLIANCE_REFRESH_SECONDS
    try:
        connection = get_shop_connection(shop_id, database=str(database))
        if connection is None:
            return []
        placeholders = ",".join("?" for _ in item_ids)
        with connect_database(database) as conn:
            tables = {
                str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            if "ebayListingCompliance" not in tables:
                return item_ids
            compliance = {
                str(row[0]): row[1:]
                for row in conn.execute(
                    f"""SELECT ebayId, marketplaceId, complianceAppliedAt, lastError, updated
                        FROM ebayListingCompliance
                        WHERE shopId=? AND ebayId IN ({placeholders})""",
                    (int(shop_id), *item_ids),
                ).fetchall()
            }
            marketplaces = {}
            if "ebayListingRoutes" in tables:
                marketplaces.update(
                    {
                        str(row[0]): str(row[1] or "")
                        for row in conn.execute(
                            f"""SELECT ebayId, marketplaceId FROM ebayListingRoutes
                            WHERE shopId=? AND ebayId IN ({placeholders})""",
                            (int(shop_id), *item_ids),
                        ).fetchall()
                    }
                )
            if "ebayDiscoveredListings" in tables:
                for ebay_id, marketplace_id in conn.execute(
                    f"""SELECT ebayId, marketplaceId FROM ebayDiscoveredListings
                        WHERE shopId=? AND ebayId IN ({placeholders})""",
                    (int(shop_id), *item_ids),
                ).fetchall():
                    marketplaces.setdefault(str(ebay_id), str(marketplace_id or ""))
            config_updated: dict[str, int] = {}
            if "ebayMarketplaceItemLocations" in tables:
                for marketplace_id, updated in conn.execute(
                    """SELECT marketplaceId, updated FROM ebayMarketplaceItemLocations
                       WHERE ebayAccountId=?""",
                    (int(connection.account_id),),
                ).fetchall():
                    config_updated[str(marketplace_id)] = max(
                        config_updated.get(str(marketplace_id), 0), int(updated or 0)
                    )
            if "ebaySellerMarketplaceConfigs" in tables:
                for marketplace_id, updated in conn.execute(
                    """SELECT marketplaceId, updated FROM ebaySellerMarketplaceConfigs
                       WHERE ebayAccountId=?""",
                    (int(connection.account_id),),
                ).fetchall():
                    config_updated[str(marketplace_id)] = max(
                        config_updated.get(str(marketplace_id), 0), int(updated or 0)
                    )
    except sqlite3.OperationalError:
        # Preserve the established behavior when an old/test schema cannot
        # provide freshness metadata.
        return item_ids

    due = []
    for ebay_id in item_ids:
        state = compliance.get(ebay_id)
        if state is None:
            due.append(ebay_id)
            continue
        stored_marketplace, applied_at, last_error, updated_at = state
        marketplace_id = marketplaces.get(ebay_id) or str(stored_marketplace or "")
        if marketplace_id and marketplace_id != str(stored_marketplace or ""):
            due.append(ebay_id)
        elif last_error:
            if int(updated_at or 0) <= cutoff:
                due.append(ebay_id)
        elif applied_at is None:
            due.append(ebay_id)
        elif config_updated.get(marketplace_id, 0) > int(applied_at):
            due.append(ebay_id)
    return due


def _apply_item_location_compliance(
    shop_id: int,
    ebay_ids,
    *,
    database=DATABASE,
    warnings: list[str] | None = None,
) -> int:
    """Apply item origin and manufacturer warranty even without commerce changes."""

    item_ids = [str(value).strip() for value in ebay_ids if str(value).strip()]
    if not item_ids:
        return 0
    try:
        connection = get_shop_connection(shop_id, database=str(database))
        if connection is None or not connection.enabled or connection.update_mode not in {"api", "both"}:
            return 0
        routes = get_listing_routes(shop_id, item_ids, database=database)
    except sqlite3.OperationalError:
        return 0
    fallback_marketplace = get_shop_ebay_marketplace(shop_id)
    groups: dict[tuple[str, str], list[tuple[str, EbayListingRoute | None]]] = {}
    for ebay_id in item_ids:
        route = routes.get(ebay_id)
        marketplace_id = route.marketplace_id if route else fallback_marketplace
        api_model = route.api_model if route else "trading"
        groups.setdefault((marketplace_id, api_model), []).append((ebay_id, route))

    def token_provider(force_refresh=False):
        return get_valid_access_token(shop_id, force_refresh=force_refresh, database=str(database))

    calls = 0
    inventory_client = EbayInventoryClient(token_provider)
    taxonomy = LazyTaxonomyResolver(TaxonomyRepository(database), EbayTaxonomyClient())
    source_brands = _listing_source_brands(shop_id, item_ids, database=database)
    for (marketplace_id, api_model), values in groups.items():
        if api_model != "inventory":
            if warnings is not None:
                warnings.extend(
                    f"Listing {ebay_id}: conformité différée jusqu'à la migration Inventory API"
                    for ebay_id, _route in values
                )
            continue
        configured = get_marketplace_item_location(connection.account_id, marketplace_id, database=database)
        location = None
        if configured is not None:
            location = ensure_marketplace_item_location(
                shop_id, marketplace_id, database=database, client=inventory_client
            )
            if location is not None:
                calls += 1  # updateInventoryLocation
        if api_model == "trading":
            trading = EbayClient(
                load_ebay_config(shop_id, get_ebay_marketplace_site_id(marketplace_id)),
                token_provider=token_provider,
            )
            for ebay_id, _route in values:
                compliance = get_listing_compliance(shop_id, ebay_id, database=database) or empty_compliance(
                    shop_id, ebay_id, marketplace_id
                )
                managed = is_vevor(source_brands.get(ebay_id))
                policy_ids = _vevor_policy_ids(
                    connection.account_id,
                    marketplace_id,
                    managed=managed,
                    database=database,
                )
                duration = 1 if managed else compliance.warranty_duration
                unit = "YEAR" if managed else compliance.warranty_unit
                warranty = None
                compliance_error = None
                if duration and unit:
                    live = trading.get_listing_content(ebay_id)
                    definitions = taxonomy.get_or_refresh_category_aspects(marketplace_id, live.category_id)
                    resolution = resolve_warranty_aspect(marketplace_id, definitions, duration, unit, database=database)
                    _record_aspect_resolution_safely(
                        resolution,
                        shop_id=shop_id,
                        ebay_id=ebay_id,
                        marketplace_id=marketplace_id,
                        category_id=live.category_id,
                        database=database,
                    )
                    definition = resolution.definition
                    if resolution.outcome != "resolved":
                        compliance_error = (
                            resolution.message
                            or (f"eBay Taxonomy has no manufacturer warranty aspect for category {live.category_id}")
                            if resolution.outcome == "required_missing"
                            else None
                        )
                        if warnings is not None:
                            warnings.append(f"Listing {ebay_id}: garantie ignorée ({resolution.outcome})")
                        aspects = list(live.aspects)
                    else:
                        warranty = (definition.name, resolution.value)
                        aspects = [(name, value) for name, value in live.aspects if name != definition.name]
                        aspects.append(warranty)
                    policy_update = policy_ids if policy_ids and _listing_policy_ids(live) != policy_ids else None
                    # Even when this category exposes no warranty aspect, keep
                    # applying location and VEVOR DE business policies. Only the
                    # unsupported warranty is set aside for this listing.
                    if warranty or location or policy_update:
                        trading.revise_fixed_price_content(
                            ebay_id,
                            category_id=live.category_id,
                            title=live.title,
                            description=live.description_html,
                            image_urls=live.images,
                            aspects=tuple(aspects),
                            item_location=(
                                {"country": location.country, "city": location.city, "postalCode": location.postal_code}
                                if location
                                else None
                            ),
                            seller_policy_ids=policy_update,
                        )
                        calls += 1
                elif location:
                    trading.revise_fixed_price_location(
                        ebay_id,
                        country=location.country,
                        city=location.city,
                        postal_code=location.postal_code,
                    )
                    calls += 1
                else:
                    continue
                record_compliance_applied(
                    shop_id,
                    ebay_id,
                    marketplace_id,
                    duration=duration,
                    unit=unit,
                    source="vevor" if managed else compliance.warranty_source,
                    aspect_name=warranty[0] if warranty else compliance.warranty_aspect_name,
                    ebay_value=warranty[1] if warranty else compliance.warranty_ebay_value,
                    location_applied=location is not None,
                    warranty_applied=warranty is not None,
                    warranty_skipped=(bool(duration and unit) and warranty is None and compliance_error is None),
                    error=compliance_error,
                    database=database,
                )
            continue
        for ebay_id, route in values:
            if route is None:
                continue
            try:
                calls += _apply_inventory_item_compliance(
                    shop_id,
                    ebay_id,
                    route,
                    marketplace_id,
                    ebay_account_id=connection.account_id,
                    source_brand=source_brands.get(ebay_id),
                    location=location,
                    taxonomy=taxonomy,
                    inventory_client=inventory_client,
                    warnings=warnings,
                    database=database,
                )
            except Exception as exc:
                compliance = get_listing_compliance(shop_id, ebay_id, database=database) or empty_compliance(
                    shop_id, ebay_id, marketplace_id
                )
                managed = is_vevor(source_brands.get(ebay_id))
                record_compliance_applied(
                    shop_id,
                    ebay_id,
                    marketplace_id,
                    duration=1 if managed else compliance.warranty_duration,
                    unit="YEAR" if managed else compliance.warranty_unit,
                    source="vevor" if managed else compliance.warranty_source,
                    aspect_name=compliance.warranty_aspect_name,
                    ebay_value=compliance.warranty_ebay_value,
                    error=str(exc),
                    database=database,
                )
                if warnings is not None:
                    warnings.append(f"Listing {ebay_id}: conformité différée ({exc})")
    return calls


def _apply_inventory_item_compliance(
    shop_id: int,
    ebay_id: str,
    route: EbayListingRoute,
    marketplace_id: str,
    *,
    ebay_account_id: int,
    source_brand: object,
    location,
    taxonomy,
    inventory_client: EbayInventoryClient,
    warnings: list[str] | None,
    database=DATABASE,
) -> int:
    compliance = get_listing_compliance(shop_id, ebay_id, database=database) or empty_compliance(
        shop_id, ebay_id, marketplace_id
    )
    managed = is_vevor(source_brand)
    policy_ids = _vevor_policy_ids(ebay_account_id, marketplace_id, managed=managed, database=database)
    duration = 1 if managed else compliance.warranty_duration
    unit = "YEAR" if managed else compliance.warranty_unit
    warranty = None
    compliance_error = None
    calls = 0
    if duration and unit and route.sku:
        category_id = _listing_category_id(shop_id, ebay_id, database=database)
        definitions = taxonomy.get_or_refresh_category_aspects(marketplace_id, category_id)
        resolution = resolve_warranty_aspect(marketplace_id, definitions, duration, unit, database=database)
        _record_aspect_resolution_safely(
            resolution,
            shop_id=shop_id,
            ebay_id=ebay_id,
            marketplace_id=marketplace_id,
            category_id=category_id,
            database=database,
        )
        definition = resolution.definition
        if resolution.outcome != "resolved":
            compliance_error = (
                resolution.message or (f"A required manufacturer warranty value is missing for category {category_id}")
                if resolution.outcome == "required_missing"
                else None
            )
            if warnings is not None:
                warnings.append(f"Listing {ebay_id}: garantie ignorée ({resolution.outcome})")
        else:
            warranty = (definition.name, resolution.value)
            item_document = inventory_client.get_inventory_item(route.sku, marketplace_id)
            _sanitize_inventory_item_for_replace(item_document)
            product = item_document.setdefault("product", {})
            aspects = product.setdefault("aspects", {})
            aspects[definition.name] = [warranty[1]]
            inventory_client.create_or_replace_inventory_item(route.sku, item_document, marketplace_id)
            calls += 1
    if (location or policy_ids) and route.offer_id:
        offer_document = inventory_client.get_offer_document(route.offer_id, marketplace_id)
        offer_changed = False
        if location and offer_document.get("merchantLocationKey") != location.merchant_location_key:
            offer_document["merchantLocationKey"] = location.merchant_location_key
            offer_changed = True
        if policy_ids:
            current_policy_ids = _offer_policy_ids(offer_document)
            config = get_seller_marketplace_config(
                ebay_account_id, marketplace_id, database=database
            )
            if (
                config is not None
                and config.fallback_return_policy_id
                and current_policy_ids.get("returnPolicyId")
                == config.fallback_return_policy_id
            ):
                # eBay already required the seller-paid category fallback for
                # this offer. Daily compliance must not revert it.
                policy_ids = {
                    **policy_ids,
                    "returnPolicyId": config.fallback_return_policy_id,
                }
        if policy_ids and _offer_policy_ids(offer_document) != policy_ids:
            offer_document["listingPolicies"] = dict(policy_ids)
            offer_changed = True
        if offer_changed:
            for response_only in ("offerId", "status", "listing", "listingStartDate", "listingId"):
                offer_document.pop(response_only, None)
            inventory_client.update_offer(route.offer_id, offer_document, marketplace_id)
            calls += 1
    if location or warranty or policy_ids or (duration and unit and route.sku):
        record_compliance_applied(
            shop_id,
            ebay_id,
            marketplace_id,
            duration=duration,
            unit=unit,
            source="vevor" if managed else compliance.warranty_source,
            aspect_name=warranty[0] if warranty else compliance.warranty_aspect_name,
            ebay_value=warranty[1] if warranty else compliance.warranty_ebay_value,
            location_applied=location is not None,
            warranty_applied=warranty is not None,
            warranty_skipped=(bool(duration and unit) and warranty is None and compliance_error is None),
            error=compliance_error,
            database=database,
        )
    return calls


def _sanitize_inventory_item_for_replace(item_document: dict) -> None:
    """Drop an optional zero/invalid weight that eBay GET returns but PUT rejects."""

    package = item_document.get("packageWeightAndSize")
    if not isinstance(package, dict):
        return
    weight = package.get("weight")
    if isinstance(weight, dict):
        try:
            valid = Decimal(str(weight.get("value"))).is_finite() and Decimal(str(weight.get("value"))) > 0
        except (InvalidOperation, TypeError, ValueError):
            valid = False
        if not valid:
            package.pop("weight", None)
    if not package or package == {"shippingIrregular": False}:
        item_document.pop("packageWeightAndSize", None)


def _record_aspect_resolution_safely(resolution, **kwargs) -> None:
    """Observability must not affect publication or synchronization."""

    try:
        record_aspect_resolution(resolution, **kwargs)
    except Exception:
        pass


def _vevor_policy_ids(
    ebay_account_id: int,
    marketplace_id: str,
    *,
    managed: bool,
    database=DATABASE,
) -> dict[str, str] | None:
    if not managed or marketplace_id not in VEVOR_POLICY_COMPLIANCE_MARKETPLACES:
        return None
    config = get_seller_marketplace_config(ebay_account_id, marketplace_id, database=database)
    if config is None or not config.enabled:
        raise ListingContractError(f"enabled seller policies are missing for VEVOR {marketplace_id} compliance")
    return {
        "paymentPolicyId": config.payment_policy_id,
        "fulfillmentPolicyId": config.fulfillment_policy_id,
        "returnPolicyId": config.return_policy_id,
    }


def _listing_policy_ids(listing) -> dict[str, str]:
    return {
        "paymentPolicyId": str(listing.payment_policy_id or ""),
        "fulfillmentPolicyId": str(listing.fulfillment_policy_id or ""),
        "returnPolicyId": str(listing.return_policy_id or ""),
    }


def _offer_policy_ids(offer: dict) -> dict[str, str]:
    policies = offer.get("listingPolicies")
    if not isinstance(policies, dict):
        policies = {}
    return {
        "paymentPolicyId": str(policies.get("paymentPolicyId") or ""),
        "fulfillmentPolicyId": str(policies.get("fulfillmentPolicyId") or ""),
        "returnPolicyId": str(policies.get("returnPolicyId") or ""),
    }


def _listing_source_brands(shop_id: int, ebay_ids, *, database=DATABASE) -> dict[str, str]:
    ids = sorted({str(value) for value in ebay_ids if str(value)})
    if not ids:
        return {}
    placeholders = ",".join("?" for _ in ids)
    try:
        with connect_database(database) as conn:
            rows = conn.execute(
                f"""SELECT CAST(listing.ebayId AS TEXT), COALESCE(provider.label, ''),
                           COALESCE(product.url, '')
                    FROM listings listing
                    JOIN products product ON product.id=listing.productId
                    LEFT JOIN providers provider ON provider.id=product.providerId
                    WHERE listing.shopId=? AND CAST(listing.ebayId AS TEXT) IN ({placeholders})""",
                (int(shop_id), *ids),
            ).fetchall()
    except sqlite3.OperationalError:
        return {}
    return {str(row[0]): f"{row[1]} {str(row[2]).replace('.', ' ')}" for row in rows}


def _listing_category_id(shop_id: int, ebay_id: str, *, database=DATABASE) -> str:
    value = resolve_discovered_listing_category_id(
        int(shop_id), str(ebay_id), database=database
    )
    if not value:
        raise ListingContractError(f"eBay category is missing for listing {ebay_id}")
    return value


def _shop_listing_update_limit(shop_id: int, database) -> int | None:
    """Return the shop safety cap so a large delta is split instead of aborted."""

    try:
        connection = get_shop_connection(shop_id, database=str(database))
    except sqlite3.OperationalError:
        return None
    if connection is None:
        return None
    if not connection.enabled or connection.update_mode not in {"api", "both"}:
        return None
    return max(1, int(connection.max_updates_per_run))


def _apply_price_change_guard(shop_id: int, rows, *, database=DATABASE):
    values = list(rows or [])
    if not values:
        return values, []
    ebay_ids = [str(row[1]) for row in values]
    try:
        routes = get_listing_routes(shop_id, ebay_ids, database=database)
    except sqlite3.OperationalError:
        routes = {}
    settings_by_marketplace = {}
    costs = _listing_source_costs(shop_id, ebay_ids, database)
    advertising_rates = get_listing_advertising_rates(shop_id, ebay_ids, database=database)
    allowed = []
    warnings = []
    for row in values:
        ebay_id = str(row[1])
        route = routes.get(ebay_id)
        marketplace_id = route.marketplace_id if route else None
        if marketplace_id not in settings_by_marketplace:
            settings_by_marketplace[marketplace_id] = (
                get_marketplace_profit_settings(shop_id, marketplace_id, database=database)
                if marketplace_id
                else get_shop_profit_settings(shop_id, database=database)
            )
        settings = settings_by_marketplace[marketplace_id]
        if settings is None:
            allowed.append(row)
            continue
        try:
            quantity = int(row[2])
            new_price = Decimal(str(row[3])).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        except (InvalidOperation, ValueError, TypeError):
            allowed.append(row)
            continue
        if quantity <= 0:
            allowed.append(row)
            continue
        cost = costs.get(ebay_id)
        if cost is None:
            allowed.append(row)
            continue
        floor = minimum_selling_price(cost, settings, advertising_rate=advertising_rates.get(ebay_id))
        if floor is None or new_price >= floor:
            allowed.append(row)
            continue
        warnings.append(
            f"Skipped eBay listing {ebay_id}: selling price {format(new_price, 'f')} "
            f"is below supplier cost + eBay fees {format(floor, 'f')}"
        )
    return allowed, warnings


def _listing_source_costs(shop_id: int, ebay_ids, database) -> dict[str, Decimal]:
    item_ids = sorted({str(item_id) for item_id in ebay_ids if str(item_id)})
    if not item_ids:
        return {}
    placeholders = ",".join("?" for _ in item_ids)
    try:
        with connect_database(database) as conn:
            rows = conn.execute(
                f"""
                SELECT CAST(listing.ebayId AS TEXT), product.price
                FROM listings listing
                JOIN products product ON product.id = listing.productId
                WHERE listing.shopId = ?
                  AND CAST(listing.ebayId AS TEXT) IN ({placeholders})
                """,
                (int(shop_id), *item_ids),
            ).fetchall()
    except sqlite3.OperationalError:
        return {}
    costs = {}
    for ebay_id, price in rows:
        try:
            cost = Decimal(str(price))
        except (InvalidOperation, ValueError, TypeError):
            continue
        if cost.is_finite() and cost >= 0:
            costs[str(ebay_id)] = cost
    return costs


def _update_routed_listings(shop_id, updates, connection, *, database) -> EbayUpdateResult:
    try:
        routes = get_listing_routes(shop_id, [update.item_id for update in updates], database=database)
    except sqlite3.OperationalError as exc:
        if "no such table" not in str(exc).lower():
            raise
        routes = {}

    def token_provider(force_refresh=False):
        return get_valid_access_token(shop_id, force_refresh=force_refresh, database=str(database))

    inventory_client = EbayInventoryClient(token_provider)
    routes, reconciliation_warnings, reconciliation_calls = _reconcile_missing_inventory_routes(
        shop_id,
        [update.item_id for update in updates],
        routes,
        connection,
        inventory_client,
        database=database,
    )
    inventory_groups: dict[str, list[tuple[EbayListingUpdate, EbayListingRoute]]] = {}
    skipped_warnings: list[str] = list(reconciliation_warnings)
    skipped_errors: dict[str, str] = {}
    for update in updates:
        route = routes.get(update.item_id)
        if route is None:
            message = (
                f"Listing {update.item_id}: Inventory API route is missing after "
                "read-only reconciliation; no eBay write was performed"
            )
            skipped_warnings.append(message)
            skipped_errors[update.item_id] = message
            continue
        if route.ebay_account_id is not None and route.ebay_account_id != connection.account_id:
            raise EbayConfigurationError(f"Listing {update.item_id} belongs to another eBay seller account")
        if route.api_model != "inventory":
            message = (
                f"Listing {update.item_id}: {route.api_model} route is not writable; "
                "migrate it to Inventory API before synchronization"
            )
            skipped_warnings.append(message)
            skipped_errors[update.item_id] = message
            continue
        inventory_groups.setdefault(route.marketplace_id, []).append((update, route))

    result = EbayUpdateResult(
        warnings=skipped_warnings,
        calls=reconciliation_calls,
        errors=skipped_errors,
    )
    for marketplace_id, values in inventory_groups.items():
        for offset in range(0, len(values), 25):
            chunk = values[offset : offset + 25]
            payload = []
            offer_to_item = {}
            sku_to_item = {}
            currency = marketplace_currency(marketplace_id)
            for update, route in chunk:
                if not route.offer_id or not route.sku:
                    raise EbayConfigurationError(f"Inventory route for {update.item_id} has no offerId or SKU")
                offer_to_item[route.offer_id] = update.item_id
                sku_to_item[route.sku] = update.item_id
                payload.append(
                    {
                        "sku": route.sku,
                        "shipToLocationAvailability": {"quantity": update.quantity},
                        "offers": [
                            {
                                "offerId": route.offer_id,
                                "availableQuantity": update.quantity,
                                "price": {"currency": currency, "value": format(update.price, "f")},
                            }
                        ],
                    }
                )
            try:
                partial = inventory_client.bulk_update_price_quantity(payload, marketplace_id)
            except EbayInventoryRequestError as exc:
                # Authentication, permissions and throttling affect the whole
                # seller account. Stop explicitly after the client exhausted
                # its safe retry policy instead of hammering every next batch.
                if exc.status_code in {401, 403, 429}:
                    raise
                message = (
                    f"{exc} (attempts={getattr(exc, 'attempt_count', 1)}, "
                    f"requestId={exc.request_id or 'none'}, "
                    f"errorIds={','.join(exc.error_ids) or 'none'})"
                )
                for update, _route in chunk:
                    result.errors[update.item_id] = message
                result.warnings.append(
                    f"Batch skipped after eBay rejection for Item IDs "
                    f"{', '.join(update.item_id for update, _route in chunk)}: {message}"
                )
                result.calls += max(1, int(getattr(exc, "attempt_count", 1)))
                continue
            result.updated_item_ids.extend(
                offer_to_item[offer_id] for offer_id in partial.successful_offer_ids if offer_id in offer_to_item
            )
            result.warnings.extend(partial.warnings)
            for identity, message in partial.errors:
                item_id = offer_to_item.get(identity) or sku_to_item.get(identity)
                if item_id:
                    result.errors[item_id] = message
                    if _is_confirmed_policy_removal(message):
                        _isolate_policy_removed_listing(
                            shop_id,
                            item_id,
                            marketplace_id=marketplace_id,
                            sku=next(
                                (route.sku for update, route in chunk if update.item_id == item_id),
                                "",
                            ),
                            message=message,
                            database=database,
                            warnings=result.warnings,
                        )
            result.calls += partial.attempts
    return result


def _is_confirmed_policy_removal(message: object) -> bool:
    value = str(message or "")
    return "25097" in value and "removed for violating" in value.casefold()


def _isolate_policy_removed_listing(
    shop_id: int,
    item_id: str,
    *,
    marketplace_id: str,
    sku: str,
    message: str,
    database,
    warnings: list[str],
) -> None:
    """Stop retrying an Item ID eBay explicitly confirms as policy-removed."""

    details = {
        "policyId": "25097",
        "policyText": str(message),
        "marketplaceId": str(marketplace_id),
        "sku": str(sku),
        "ebayWritePerformed": False,
    }
    try:
        from projects.seller_workspace.services.ebay.listing_restrictions import (
            record_restriction_detection,
        )
        record_restriction_detection(
            int(shop_id), str(item_id), substatus="removed",
            marketplace_id=str(marketplace_id), policy_id="25097",
            policy_text=str(message), source="ebay_inventory_update",
            fallback=details, database=database,
        )
        warnings.append(
            f"Listing {item_id}: eBay policy removal 25097 confirmed; "
            "automatic updates blocked and listing archived as Restricted"
        )
    except Exception as exc:
        warnings.append(f"Listing {item_id}: unable to persist policy-removal isolation ({exc})")


def _reconcile_missing_inventory_routes(
    shop_id: int,
    ebay_ids,
    routes: dict[str, EbayListingRoute],
    connection,
    inventory_client: EbayInventoryClient,
    *,
    database=DATABASE,
) -> tuple[dict[str, EbayListingRoute], list[str], int]:
    """Recover an existing published Offer route without creating or relisting it."""

    missing = [str(value) for value in ebay_ids if str(value) not in routes]
    if not missing:
        return routes, [], 0
    placeholders = ",".join("?" for _ in missing)
    try:
        with connect_database(database) as conn:
            rows = conn.execute(
                f"""SELECT ebayId, marketplaceId, sku
                    FROM ebayDiscoveredListings
                    WHERE shopId=? AND ebayId IN ({placeholders})
                      AND remoteState='active' AND sku<>''""",
                (int(shop_id), *missing),
            ).fetchall()
    except sqlite3.OperationalError:
        return routes, [], 0

    recovered = dict(routes)
    warnings: list[str] = []
    calls = 0
    for ebay_id, marketplace_id, sku in rows:
        normalized_id = str(ebay_id)
        try:
            offers = inventory_client.get_offers(str(sku), str(marketplace_id))
            calls += 1
        except Exception as exc:
            warnings.append(f"Listing {normalized_id}: Inventory route reconciliation failed ({exc})")
            continue
        matches = [offer for offer in offers if str(offer.listing_id or "") == normalized_id]
        if len(matches) != 1:
            warnings.append(
                f"Listing {normalized_id}: no unique published Inventory offer matched "
                f"SKU {sku} (offers={len(offers)}); no eBay write was performed"
            )
            continue
        offer = matches[0]
        route = EbayListingRoute(
            int(shop_id),
            normalized_id,
            int(connection.account_id),
            str(marketplace_id),
            "inventory",
            offer.offer_id,
            str(sku),
        )
        save_inventory_listing_route(route, database=database)
        recovered[normalized_id] = route
        try:
            from projects.seller_workspace.services.ebay.activity import record_activity_event

            record_activity_event(
                shop_id,
                "sync",
                "inventory_route_recovered",
                "Existing eBay Inventory route recovered",
                subject_type="ebay_listing",
                subject_id=normalized_id,
                marketplace_id=str(marketplace_id),
                source="automatic_sync",
                details={"offerId": offer.offer_id, "sku": str(sku)},
                database=database,
            )
        except Exception:
            pass
        warnings.append(f"Listing {normalized_id}: existing Inventory route recovered from eBay")
    return recovered, warnings, calls
