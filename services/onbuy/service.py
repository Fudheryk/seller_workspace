from __future__ import annotations

import time
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE
from projects.seller_workspace.services.ebay.activity import record_activity_event
from projects.seller_workspace.services.marketplaces.audit import record_api_call
from projects.seller_workspace.services.marketplaces.repository import (
    list_delivery_destinations,
    save_competition,
    upsert_catalog_match,
)
from projects.seller_workspace.services.onbuy.client import OnBuyClient
from projects.seller_workspace.services.onbuy.config import OnBuyConfig, load_onbuy_config
from projects.seller_workspace.services.onbuy.mappings import (
    map_check_winning,
    map_listing_browse,
    map_product_search,
)
from projects.seller_workspace.services.onbuy.repository import (
    get_listings_by_sku,
    import_remote_listing,
    list_catalog,
    list_offers,
    listing_skus,
)
from projects.seller_workspace.services.onbuy.schema import initialize_onbuy_schema
from projects.seller_workspace.services.onbuy.source import get_vevor_product_for_shop


class OnBuyService:
    def __init__(
        self,
        shop_id: int,
        *,
        database: str | Path = DATABASE,
        environment: str | None = None,
        config: OnBuyConfig | None = None,
        client: OnBuyClient | None = None,
    ) -> None:
        self.shop_id = int(shop_id)
        self.database = database
        self.config = config or load_onbuy_config(shop_id, environment=environment)
        initialize_onbuy_schema(database)
        self.client = client or OnBuyClient(self.config, audit=self._audit)

    def connection_status(self) -> dict:
        destinations = list_delivery_destinations(
            self.shop_id, "ONBUY", self.config.marketplace_ref.market_code,
            database=self.database,
        )
        if not destinations:
            destinations = [
                {
                    "destinationCode": "england",
                    "label": "England",
                    "countryCode": "GB",
                    "regionCode": "GB-ENG",
                    "postalCode": None,
                    "enabled": 0,
                },
                {
                    "destinationCode": "wales",
                    "label": "Wales",
                    "countryCode": "GB",
                    "regionCode": "GB-WLS",
                    "postalCode": None,
                    "enabled": 0,
                },
            ]
        return {
            "marketplace": "ONBUY",
            "marketCode": self.config.marketplace_ref.market_code,
            "currency": self.config.marketplace_ref.currency,
            "locale": self.config.marketplace_ref.locale,
            "legacySiteId": self.config.marketplace_ref.legacy_site_id,
            "environment": self.config.environment,
            "configured": self.config.configured,
            "canRead": self.config.can_read,
            "canWrite": self.config.can_write,
            "message": "Connected" if self.config.can_read else "Connexion OnBuy non configurée",
            "destinations": destinations,
        }

    def catalog(self, **filters):
        return list_catalog(
            self.shop_id,
            market_code=self.config.marketplace_ref.market_code,
            database=self.database,
            **filters,
        )

    def offers(self, **filters):
        return list_offers(
            self.shop_id,
            market_code=self.config.marketplace_ref.market_code,
            environment=self.config.environment,
            database=self.database,
            **filters,
        )

    def discover(self, product_ids) -> dict:
        requested = tuple(dict.fromkeys(int(value) for value in product_ids))
        if not requested:
            raise ValueError("at least one product ID is required")
        if len(requested) > 100:
            raise ValueError("at most 100 products may be discovered at once")
        results = []
        now = int(time.time())
        for product_id in requested:
            product = get_vevor_product_for_shop(
                self.shop_id, product_id, database=self.database
            )
            if product is None:
                results.append({"productId": product_id, "status": "error", "error": "PRODUCT_NOT_IN_SHOP"})
                continue
            if product["identityReviewRequired"]:
                upsert_catalog_match(
                    self.shop_id,
                    product_id,
                    marketplace="ONBUY",
                    market_code=self.config.marketplace_ref.market_code,
                    status="ambiguous",
                    source="local_identity",
                    checked_at=now,
                    match_method=product["identityMethod"],
                    evidence=product["identityEvidence"],
                    database=self.database,
                )
                results.append({"productId": product_id, "status": "ambiguous", "remoteCall": False})
                continue
            field = "product_code" if product["gtin"] else "mpn"
            query = product["gtin"] or product["mpn"]
            response = self.client.search_products(field=field, query=query)
            candidates = map_product_search(response.data)
            exact = []
            if field == "product_code":
                exact = [item for item in candidates if query in item["productCodes"]]
            # Product Search does not expose MPN in its response, so an MPN result
            # remains reviewable evidence rather than an automatic association.
            if field == "product_code" and len(exact) == 1:
                status = "confirmed"
                opc = exact[0]["opc"]
                confidence = "1"
            elif not candidates:
                status = "not_found"
                opc = None
                confidence = None
            else:
                status = "ambiguous"
                opc = None
                confidence = None
            evidence = {
                "queryKind": field,
                "query": query,
                "candidateCount": len(candidates),
                "candidateOpc": [item["opc"] for item in candidates[:20]],
            }
            upsert_catalog_match(
                self.shop_id,
                product_id,
                marketplace="ONBUY",
                market_code=self.config.marketplace_ref.market_code,
                status=status,
                source="onbuy_api",
                checked_at=now,
                catalog_product_id=opc,
                match_method=field,
                confidence=confidence,
                evidence=evidence,
                database=self.database,
            )
            results.append({"productId": product_id, "status": status, "opc": opc, "remoteCall": True})
        self._activity(
            "association",
            "onbuy_catalog_discovery_completed",
            "OnBuy catalogue discovery completed",
            details={"requested": len(requested), "results": results},
        )
        return {"requested": len(requested), "results": results}

    def import_offers(self, *, limit: int = 100, offset: int = 0) -> dict:
        response = self.client.browse_listings(limit=limit, offset=offset)
        listings = map_listing_browse(response.data)
        counts = {"matched": 0, "unmatched": 0}
        for listing in listings:
            resolution = import_remote_listing(
                self.shop_id,
                listing,
                environment=self.config.environment,
                market_code=self.config.marketplace_ref.market_code,
                currency=self.config.marketplace_ref.currency,
                database=self.database,
            )
            counts[resolution] = counts.get(resolution, 0) + 1
        self._activity(
            "import",
            "onbuy_offers_imported",
            "OnBuy offers imported",
            details={"received": len(listings), **counts},
        )
        return {"received": len(listings), **counts}

    def refresh_competition(self, skus=()) -> dict:
        requested = tuple(dict.fromkeys(str(value).strip() for value in skus if str(value).strip()))
        if not requested:
            requested = listing_skus(
                self.shop_id,
                environment=self.config.environment,
                market_code=self.config.marketplace_ref.market_code,
                database=self.database,
            )
        if not requested:
            return {"requested": 0, "updated": 0}
        response = self.client.check_winning(requested)
        observed_at = int(time.time())
        positions = map_check_winning(
            response.data,
            currency=self.config.marketplace_ref.currency,
            observed_at=observed_at,
        )
        local = get_listings_by_sku(
            self.shop_id,
            requested,
            environment=self.config.environment,
            market_code=self.config.marketplace_ref.market_code,
            database=self.database,
        )
        updated = 0
        for sku, position in positions.items():
            listing = local.get(sku)
            if listing is None:
                continue
            own = position.own_offer
            lead = position.lead_offer
            save_competition(
                int(listing["id"]),
                shop_id=self.shop_id,
                marketplace="ONBUY",
                market_code=self.config.marketplace_ref.market_code,
                currency=self.config.marketplace_ref.currency,
                position=position.state.value,
                evidence_state=position.evidence.value,
                observed_at=observed_at,
                own_item_price=str(own.item.amount) if own and own.item else None,
                own_shipping_price=str(own.shipping.amount) if own and own.shipping else None,
                own_total_price=str(own.total.amount) if own and own.total else None,
                lead_item_price=str(lead.item.amount) if lead and lead.item else None,
                lead_shipping_price=str(lead.shipping.amount) if lead and lead.shipping else None,
                lead_total_price=str(lead.total.amount) if lead and lead.total else None,
                winning=True if position.state.value == "winning" else (
                    False if position.state.value == "competitor_ahead" else None
                ),
                evidence={"source": "GET /v2/listings/check-winning"},
                database=self.database,
            )
            updated += 1
        self._activity(
            "sync",
            "onbuy_competition_refreshed",
            "OnBuy competitive positions refreshed",
            details={"requested": len(requested), "updated": updated},
        )
        return {"requested": len(requested), "updated": updated}

    def _audit(self, **payload) -> None:
        record_api_call(
            shop_id=self.shop_id,
            marketplace="ONBUY",
            market_code=self.config.marketplace_ref.market_code,
            environment=self.config.environment,
            database=self.database,
            **payload,
        )

    def _activity(self, category: str, action: str, title: str, *, details: dict) -> None:
        record_activity_event(
            self.shop_id,
            category,
            action,
            title,
            marketplace_id="ONBUY_GB",
            source="onbuy",
            details=details,
            database=self.database,
        )

