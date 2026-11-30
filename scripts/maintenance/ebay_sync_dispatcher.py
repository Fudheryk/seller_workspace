#!/usr/bin/env python3
import os
import signal
import socket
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
from projects.seller_workspace.services.ebay.listing.models import SUPPORTED_MARKETPLACES  # noqa: E402
from projects.seller_workspace.services.ebay.listing.item_location import (  # noqa: E402
    SHARED_LOCATION_TEMPLATE_MARKETPLACES,
    configure_marketplace_item_location_from_shared_template,
)
from projects.seller_workspace.services.ebay.listing.seller_resolution import (  # noqa: E402
    auto_bind_existing_shop_marketplace_resources,
    provision_shop_marketplace_from_shared_template,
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


def _log(message: str) -> None:
    print(message, flush=True)


class _OpenWork:
    def __init__(self) -> None:
        self.expired = False
        self.shops: list[int] = []
        self.initial: list = []
        self.enrollment: list[int] = []


_active_work: _OpenWork | None = None


def _on_dispatcher_term(signum, _frame) -> None:
    if _active_work is not None:
        _active_work.expired = True
    _log(f"Dispatcher expired: signal {signum}")
    raise SystemExit(124)


def _release_open_work(work: _OpenWork, current_time: int) -> None:
    for shop_id in list(work.enrollment):
        try:
            finish_shop_enrollment_discovery(
                shop_id, success=False, error="dispatcher expired", now=current_time,
            )
        except Exception as exc:
            _log(f"Shop {shop_id}: could not release enrollment after expiration: {exc}")
    if work.initial:
        try:
            finish_initial_scrapes(work.initial, error="dispatcher expired", now=current_time)
        except Exception as exc:
            _log(f"Could not release initial scrapes after expiration: {exc}")
    for shop_id in list(work.shops):
        try:
            finish_automatic_sync(
                shop_id, success=False, error="dispatcher expired", now=current_time,
            )
        except Exception as exc:
            _log(f"Shop {shop_id}: could not release automatic sync after expiration: {exc}")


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
        # Initial OAuth enrollment is observational. A wrong seller/site scope
        # or a transient empty eBay response must never purge the local roster.
        persist_seller_listing_audit(
            audit_result,
            observed_at=current_time,
            purge_ended=False,
        )
        for marketplace_id in sorted(SUPPORTED_MARKETPLACES):
            try:
                copied = (
                    configure_marketplace_item_location_from_shared_template(
                        shop_id, marketplace_id, now=current_time,
                    )
                    if marketplace_id in SHARED_LOCATION_TEMPLATE_MARKETPLACES
                    else None
                )
                if copied is not None:
                    _log(
                        f"Shop {shop_id}: copied {marketplace_id} inventory "
                        f"location template as {copied.merchant_location_key}"
                    )
            except Exception as exc:
                # A reusable address is a convenience, not a reason to lose a
                # successful read-only seller/listing discovery.
                _log(
                    f"Shop {shop_id}: could not copy {marketplace_id} inventory "
                    f"location template: {exc}"
                )
            try:
                bound = auto_bind_existing_shop_marketplace_resources(
                    shop_id, marketplace_id,
                )
                if bound is None:
                    bound = provision_shop_marketplace_from_shared_template(
                        shop_id, marketplace_id,
                    )
                if bound is not None:
                    _log(
                        f"Shop {shop_id}: provisioned and bound {marketplace_id} "
                        "payment, shipping, return and fallback return policies"
                    )
            except Exception as exc:
                # Ambiguous/missing policies remain an onboarding action and do
                # not invalidate seller/listing discovery.
                _log(
                    f"Shop {shop_id}: could not bind existing {marketplace_id} "
                    f"policies: {exc}"
                )
        audit = audit_result.to_dict()
        finish_shop_enrollment_discovery(
            shop_id,
            success=True,
            marketplaces=[value.to_dict() for value in marketplaces],
            listing_audit=audit,
            now=current_time,
        )
        print(
            f"Shop {shop_id}: enrollment discovery completed; "
            f"{audit['remoteActiveCount']} active eBay listing(s) observed; "
            "ended or missing candidates retained for operator review"
        )
        return True
    except Exception as exc:
        finish_shop_enrollment_discovery(shop_id, success=False, error=str(exc), now=current_time)
        print(f"Shop {shop_id}: enrollment discovery failed: {exc}", file=sys.stderr)
        return False


def _dispatch_body(current_time: int, work: _OpenWork) -> int:
    from projects.seller_workspace.services.ebay.performance_collection import (
        run_due_ad_report,
        run_due_daily_traffic_retry,
        run_due_performance_retry,
    )

    _log("Dispatcher step daily-traffic-watch start")
    try:
        from datetime import datetime, timezone
        from projects.seller_workspace.services.ebay.performance_collection import (
            enabled_performance_shop_ids,
            watch_missed_daily_traffic,
        )
        moment = datetime.fromtimestamp(current_time, timezone.utc)
        for shop_id in enabled_performance_shop_ids():
            watched = watch_missed_daily_traffic(moment, shop_id=shop_id)
            _log(
                f"Shop {shop_id}: daily traffic watch "
                f"opened={watched.get('opened')} closed={watched.get('closed')}"
            )
    except Exception as exc:
        _log(f"Daily traffic watch failed: {exc}")
    _log("Dispatcher step daily-traffic-watch end")
    _log("Dispatcher step daily-traffic-retry start")
    try:
        daily_retry = run_due_daily_traffic_retry(now=current_time)
    except Exception as exc:
        daily_retry = None
        _log(f"Daily traffic retry failed: {exc}")
    _log("Dispatcher step daily-traffic-retry end")
    if daily_retry is not None:
        _log(
            f"Daily traffic retry {daily_retry.get('status')}: "
            f"{daily_retry.get('marketplaceId')} {daily_retry.get('day')} "
            f"calls={daily_retry.get('calls')} {daily_retry.get('reason', '')}"
        )

    _log("Dispatcher step historical-backfill start")
    try:
        performance_retry = run_due_performance_retry(now=current_time)
    except Exception as exc:
        performance_retry = None
        _log(f"Listing performance retry failed: {exc}")
    _log("Dispatcher step historical-backfill end")
    _log("Dispatcher step advertising-report start")
    try:
        ad_report = run_due_ad_report(now=current_time)
    except Exception as exc:
        ad_report = None
        _log(f"Advertising report failed: {exc}")
    _log("Dispatcher step advertising-report end")
    if ad_report is not None:
        _log(
            f"Shop {ad_report['shopId']}: advertising {ad_report['day']} "
            f"{ad_report['marketplaceId']} {ad_report['status']}"
        )
    try:
        from datetime import datetime, timezone
        from zoneinfo import ZoneInfo
        paris_hour = datetime.fromtimestamp(current_time, timezone.utc).astimezone(
            ZoneInfo("Europe/Paris")
        ).hour
        if paris_hour >= 8:
            from projects.seller_workspace.services.ebay.ads_automation import (
                run_due_ads_automation,
            )
            for ads_result in run_due_ads_automation(
                now=datetime.fromtimestamp(current_time, timezone.utc)
            ):
                if ads_result["status"] != "already_completed":
                    _log(
                        f"Shop {ads_result['shopId']}: Ads automation "
                        f"{ads_result['marketplaceId']} {ads_result['status']} "
                        f"evaluated={ads_result['evaluated']} "
                        f"changed={ads_result['changed']} errors={ads_result['errors']}"
                    )
    except Exception as exc:
        _log(f"Ads automation failed: {exc}")
    if performance_retry is not None:
        status = performance_retry.get("status")
        if status in {"deferred", "suspended"}:
            _log(
                f"Analytics backfill {status}: {performance_retry.get('reason', '')} "
                f"day={performance_retry.get('day')} "
                f"remaining={performance_retry.get('remaining')} "
                f"next={performance_retry.get('nextRetryAt')}"
            )
        else:
            _log(
                f"Shop {performance_retry['shopId']}: listing performance {performance_retry['day']} "
                f"{performance_retry['status']}"
            )
    _log("Dispatcher step claims start")
    # Historical CAPTCHA retries must not reintroduce Amazon into the server
    # scraper now that all Amazon storefronts are browser-only.
    due_retries = [
        retry for retry in fetch_due_scrape_retries(now=current_time) if str(retry.provider).casefold() != "amazon"
    ]
    due_product_ids = get_due_active_listing_product_ids(now=current_time)
    initial_scrapes = claim_due_initial_scrapes(now=current_time)
    work.initial = list(initial_scrapes)
    due_product_ids = sorted(set(due_product_ids) | {request.product_id for request in initial_scrapes})
    due_shop_ids = claim_due_shop_ids(now=current_time)
    work.shops = list(due_shop_ids)
    enrollment_shop_ids = claim_due_shop_enrollment_discoveries(now=current_time)
    work.enrollment = list(enrollment_shop_ids)
    _log("Dispatcher step claims end")
    _log("Dispatcher step enrollment start")
    failed = False
    for shop_id in enrollment_shop_ids:
        failed = not _run_enrollment_discovery(shop_id, current_time) or failed
        work.enrollment.remove(shop_id)
    _log("Dispatcher step enrollment end")
    if not due_retries and not due_product_ids and not due_shop_ids:
        if enrollment_shop_ids:
            _log(f"Dispatcher end status={int(failed)}")
            return int(failed)
        _log("Nothing due: no scraping or eBay API call")
        _log("Dispatcher end status=0")
        return 0

    retry_attempts = {retry.product_id: retry.attempt_index for retry in due_retries}
    _log("Dispatcher step scrape start")
    try:
        scrape_result = scrape_selected_products(
            [],
            retry_attempts,
            product_ids=due_product_ids,
        )
    except Exception as exc:
        finish_initial_scrapes(initial_scrapes, error=str(exc), now=current_time)
        work.initial = []
        for shop_id in list(work.shops):
            finish_automatic_sync(shop_id, success=False, error=str(exc), now=current_time)
            work.shops.remove(shop_id)
        _log(f"Scrape batch failed: {exc}")
        _log("Dispatcher end status=1")
        return 1
    _log("Dispatcher step scrape end")

    finish_initial_scrapes(
        initial_scrapes,
        processed_product_ids=getattr(scrape_result, "processed_product_ids", ()),
        captcha_product_ids=getattr(scrape_result, "captcha_product_ids", ()),
        now=current_time,
    )
    work.initial = []
    refresh_retrying_initial_scrapes(getattr(scrape_result, "captcha_product_ids", ()), now=current_time)

    _log("Dispatcher step publish start")
    for shop_id in list(work.shops):
        try:
            _publish(shop_id, observed_at=current_time)
            finish_automatic_sync(shop_id, success=True, now=current_time)
        except Exception as exc:
            failed = True
            finish_automatic_sync(shop_id, success=False, error=str(exc), now=current_time)
            _log(f"Shop {shop_id}: automatic eBay update failed: {exc}")
        work.shops.remove(shop_id)
    _log("Dispatcher step publish end")

    retry_success_ids = list(scrape_result.retry_success_product_ids)
    if retry_success_ids:
        complete_retrying_initial_scrapes(retry_success_ids, now=current_time)
        retry_shop_ids = get_enabled_shop_ids_for_products(retry_success_ids, now=current_time)
        for shop_id in sorted(set(retry_shop_ids) - set(due_shop_ids)):
            try:
                _publish(shop_id, retry_success_ids)
            except Exception as exc:
                failed = True
                _log(f"Shop {shop_id}: eBay update after CAPTCHA retry failed: {exc}")
    _log(f"Dispatcher end status={int(failed)}")
    return int(failed)


def run_dispatch(now: int | None = None) -> int:
    global _active_work
    current_time = int(time.time()) if now is None else int(now)
    work = _OpenWork()
    _active_work = work
    previous_term = signal.getsignal(signal.SIGTERM)
    signal.signal(signal.SIGTERM, _on_dispatcher_term)
    _log("Dispatcher start")
    try:
        return _dispatch_body(current_time, work)
    finally:
        try:
            if work.expired:
                _release_open_work(work, current_time)
                _log("Dispatcher end status=expired")
        finally:
            signal.signal(signal.SIGTERM, previous_term)
            _active_work = None


if __name__ == "__main__":
    socket.setdefaulttimeout(30)
    raise SystemExit(run_dispatch())
