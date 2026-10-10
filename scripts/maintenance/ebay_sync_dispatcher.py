#!/usr/bin/env python3
import os
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
os.chdir(PROJECT_ROOT)


def load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_env_file(PROJECT_ROOT / "projects" / "infra" / ".env")

from projects.seller_workspace.product.runner import scrape_selected_products  # noqa: E402
from projects.seller_workspace.product.scrape_retry import fetch_due_scrape_retries  # noqa: E402
from projects.seller_workspace.product.selection_repository import get_due_active_listing_product_ids  # noqa: E402
from projects.seller_workspace.services.ebay.automatic_sync import (  # noqa: E402
    claim_due_shop_ids,
    finish_automatic_sync,
    get_enabled_shop_ids_for_products,
)
from projects.seller_workspace.services.ebay.accounts import (  # noqa: E402
    claim_due_shop_enrollment_discoveries,
    finish_shop_enrollment_discovery,
)
from projects.seller_workspace.services.ebay.listing.marketplace_discovery import (  # noqa: E402
    discover_shop_seller_marketplaces,
)
from projects.seller_workspace.services.ebay.listing_protection import (  # noqa: E402
    isolate_missing_listings_after_discovery,
)
from projects.seller_workspace.services.ebay.initial_scrape import (  # noqa: E402
    claim_due_initial_scrapes,
    complete_retrying_initial_scrapes,
    finish_initial_scrapes,
    refresh_retrying_initial_scrapes,
)
from projects.seller_workspace.services.ebay.listing_audit import (  # noqa: E402
    audit_shop_seller_listings,
    persist_seller_listing_audit,
)
from projects.seller_workspace.services.ebay.service import update_changed_shop_listings  # noqa: E402
from projects.seller_workspace.shop.export import get_shop_update_rows, get_shop_update_rows_for_products  # noqa: E402


def _publish(shop_id: int, product_ids=None, *, observed_at: int | None = None) -> None:
    if observed_at is not None:
        # A sale changes eBay's live available quantity without changing the
        # last value sent by this application. Refresh that remote baseline
        # before delta filtering so an in-stock supplier item is restocked.
        audit = audit_shop_seller_listings(shop_id)
        persist_seller_listing_audit(audit, observed_at=observed_at)
    rows = (
        get_shop_update_rows(shop_id)
        if product_ids is None
        else get_shop_update_rows_for_products(shop_id, product_ids)
    )
    if not rows:
        print(f"Shop {shop_id}: no eligible eBay listing update")
        return
    result = update_changed_shop_listings(shop_id, rows)
    for warning in result.warnings:
        print(f"Shop {shop_id}: warning: {warning}")
    if not result.calls:
        print(f"Shop {shop_id}: no price or stock change; no eBay API call")
        return
    print(f"Shop {shop_id}: {result.updated_count} listing(s) updated in {result.calls} API call(s)")


def _run_enrollment_discovery(shop_id: int, current_time: int) -> bool:
    try:
        marketplaces = discover_shop_seller_marketplaces(shop_id, refresh=True)
        audit_result = audit_shop_seller_listings(shop_id)
        persist_seller_listing_audit(audit_result, observed_at=current_time)
        audit = audit_result.to_dict()
        finish_shop_enrollment_discovery(
            shop_id,
            success=True,
            marketplaces=[value.to_dict() for value in marketplaces],
            listing_audit=audit,
            now=current_time,
        )
        isolated = isolate_missing_listings_after_discovery(shop_id)
        print(
            f"Shop {shop_id}: enrollment discovery completed; "
            f"{audit['remoteActiveCount']} active eBay listing(s) observed; "
            f"{isolated} ended or missing listing(s) isolated"
        )
        return True
    except Exception as exc:
        finish_shop_enrollment_discovery(shop_id, success=False, error=str(exc), now=current_time)
        print(f"Shop {shop_id}: enrollment discovery failed: {exc}", file=sys.stderr)
        return False


def run_dispatch(now: int | None = None) -> int:
    current_time = int(time.time()) if now is None else int(now)
    from projects.seller_workspace.services.ebay.performance_collection import (
        run_due_ad_report,
        run_due_performance_retry,
    )

    try:
        performance_retry = run_due_performance_retry(now=current_time)
    except Exception as exc:
        performance_retry = None
        print(f"Listing performance retry failed: {exc}", file=sys.stderr)
    try:
        ad_report = run_due_ad_report(now=current_time)
    except Exception as exc:
        ad_report = None
        print(f"Advertising report failed: {exc}", file=sys.stderr)
    if ad_report is not None:
        print(
            f"Shop {ad_report['shopId']}: advertising {ad_report['day']} "
            f"{ad_report['marketplaceId']} {ad_report['status']}"
        )
    if performance_retry is not None:
        status = performance_retry.get("status")
        if status in {"deferred", "suspended"}:
            print(
                f"Analytics backfill {status}: {performance_retry.get('reason', '')} "
                f"day={performance_retry.get('day')} "
                f"remaining={performance_retry.get('remaining')} "
                f"next={performance_retry.get('nextRetryAt')}"
            )
        else:
            print(
                f"Shop {performance_retry['shopId']}: listing performance {performance_retry['day']} "
                f"{performance_retry['status']}"
            )
    # Historical CAPTCHA retries must not reintroduce Amazon into the server
    # scraper now that all Amazon storefronts are browser-only.
    due_retries = [
        retry for retry in fetch_due_scrape_retries(now=current_time) if str(retry.provider).casefold() != "amazon"
    ]
    due_product_ids = get_due_active_listing_product_ids(now=current_time)
    initial_scrapes = claim_due_initial_scrapes(now=current_time)
    due_product_ids = sorted(set(due_product_ids) | {request.product_id for request in initial_scrapes})
    due_shop_ids = claim_due_shop_ids(now=current_time)
    enrollment_shop_ids = claim_due_shop_enrollment_discoveries(now=current_time)
    failed = any(not _run_enrollment_discovery(shop_id, current_time) for shop_id in enrollment_shop_ids)
    if not due_retries and not due_product_ids and not due_shop_ids:
        if enrollment_shop_ids:
            return int(failed)
        print("Nothing due: no scraping or eBay API call")
        return 0

    retry_attempts = {retry.product_id: retry.attempt_index for retry in due_retries}
    try:
        scrape_result = scrape_selected_products(
            [],
            retry_attempts,
            product_ids=due_product_ids,
        )
    except Exception as exc:
        finish_initial_scrapes(initial_scrapes, error=str(exc), now=current_time)
        for shop_id in due_shop_ids:
            finish_automatic_sync(shop_id, success=False, error=str(exc), now=current_time)
        print(f"Scrape batch failed: {exc}", file=sys.stderr)
        return 1

    finish_initial_scrapes(
        initial_scrapes,
        processed_product_ids=getattr(scrape_result, "processed_product_ids", ()),
        captcha_product_ids=getattr(scrape_result, "captcha_product_ids", ()),
        now=current_time,
    )
    refresh_retrying_initial_scrapes(getattr(scrape_result, "captcha_product_ids", ()), now=current_time)

    for shop_id in due_shop_ids:
        try:
            _publish(shop_id, observed_at=current_time)
            finish_automatic_sync(shop_id, success=True, now=current_time)
        except Exception as exc:
            failed = True
            finish_automatic_sync(shop_id, success=False, error=str(exc), now=current_time)
            print(f"Shop {shop_id}: automatic eBay update failed: {exc}", file=sys.stderr)

    retry_success_ids = list(scrape_result.retry_success_product_ids)
    if retry_success_ids:
        complete_retrying_initial_scrapes(retry_success_ids, now=current_time)
        retry_shop_ids = get_enabled_shop_ids_for_products(retry_success_ids, now=current_time)
        for shop_id in sorted(set(retry_shop_ids) - set(due_shop_ids)):
            try:
                _publish(shop_id, retry_success_ids)
            except Exception as exc:
                failed = True
                print(f"Shop {shop_id}: eBay update after CAPTCHA retry failed: {exc}", file=sys.stderr)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(run_dispatch())
