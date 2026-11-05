import time
from pathlib import Path

import projects.seller_workspace.core.lock_watch as LLW
from projects.seller_workspace.core.database import DATABASE
from projects.seller_workspace.core.logging import LogLevel, console
from projects.seller_workspace.product.crawl_history import record_observations
from projects.seller_workspace.product.persistence import TOUCH_PRODUCT_UPDATED
from projects.seller_workspace.product.scrape_retry import clear_scrape_retry, schedule_captcha_retry
from projects.seller_workspace.product.scraping import scrape_product_info
from projects.seller_workspace.product.unconfirmed_archive import archive_amazon_unconfirmed
from projects.seller_workspace.services.captcha_alerts import (
    notify_captcha_detected,
    server_client_context,
)


def _record_crawl_history(product_id, url, product_info, database=None):
    observations = product_info.pop("_crawl_observations", [])
    provider = product_info.pop("_crawl_provider", "unknown")
    accepted_attempt = product_info.pop("_crawl_accepted_attempt", None)
    confidence = product_info.pop("_crawl_confidence", "unknown")
    decision_reason = product_info.pop("_crawl_decision_reason", "unknown")
    if not observations:
        return None
    try:
        run_id = record_observations(
            product_id=product_id,
            provider=provider,
            observations=observations,
            accepted_attempt=accepted_attempt,
            confidence=confidence,
            decision_reason=decision_reason,
        )
        failure = next(
            (
                (attempt, observation)
                for attempt, observation in enumerate(observations, start=1)
                if int(observation.get("http_status") or 0) >= 400
                or str(observation.get("result_code") or "")
                in {"FETCH_FAILED", "PARSE_ERROR", "PROVIDER_NOT_FOUND", "OFFLINE_OR_ERROR"}
                or str(observation.get("result_code") or "") == "VEVOR_UNCONFIRMED"
                or bool(observation.get("captcha"))
            ),
            None,
        )
        if failure:
            attempt, observation = failure
            from projects.seller_workspace.services.ebay.activity import record_product_scrape_error

            record_product_scrape_error(
                product_id,
                provider=provider,
                source_url=url,
                result_code=str(observation.get("result_code") or "UNKNOWN"),
                http_status=observation.get("http_status"),
                message=str(observation.get("error") or product_info.get("error") or "Scrape failed"),
                run_id=run_id,
                attempt=attempt,
                observed_at=int(observation.get("observed_at") or time.time()),
                captcha=bool(observation.get("captcha")),
                database=database,
            )
        return run_id
    except Exception as exc:
        console(LogLevel.ERROR, f"Could not record crawl history for product {product_id}: {exc}")
        return None


def _archive_unconfirmed_source(product_id, url, product_info):
    if product_info.get("error") != "AMAZON_UNCONFIRMED":
        return
    observations = product_info.get("_crawl_observations", [])
    if not any(observation.get("_source_html") for observation in observations):
        return
    try:
        capture_path = archive_amazon_unconfirmed(
            product_id=product_id,
            url=url,
            observations=observations,
            decision_reason=str(product_info.get("_crawl_decision_reason") or "unknown"),
        )
        console(LogLevel.INFO, f"Amazon unconfirmed source archived: {capture_path}", False)
    except Exception as exc:
        console(LogLevel.ERROR, f"Could not archive Amazon source for product {product_id}: {exc}")


def _captcha_details(product_info):
    observations = product_info.get("_crawl_observations", [])
    provider = str(product_info.get("_crawl_provider", "unknown"))
    diagnostic_text = " ".join(
        str(product_info.get(key, "")) for key in ("title", "error", "_crawl_decision_reason")
    ).upper()
    if provider == "unknown" and diagnostic_text.startswith("AMAZON_"):
        provider = "amazon"
    if any(bool(observation.get("captcha")) for observation in observations):
        return True, provider
    return "CAPTCHA" in diagnostic_text, provider


def _persist_retry_outcome(product_id, provider, reason, retry_attempt, captcha, database):
    try:
        database_kwargs = {"database": database} if database is not None else {}
        if captcha:
            schedule_captcha_retry(
                product_id,
                provider,
                reason,
                retry_attempt=retry_attempt,
                **database_kwargs,
            )
        elif retry_attempt is not None:
            clear_scrape_retry(product_id, **database_kwargs)
    except Exception as exc:
        # A missing migration must never make the established scrape/export flow fail.
        console(LogLevel.ERROR, f"Could not persist scrape retry for product {product_id}: {exc}")


def worker(
    product_queue,
    trackings,
    insert_tracking_queue,
    update_tracking_queue,
    update_product_queue,
    lock_level,
    outcome_queue=None,
    retry_database=None,
):
    console(LogLevel.INFO, "Starting worker thread", False)
    try:
        while True:
            LLW.wait_for_unlock(lock_level, "run")
            product = product_queue.get()
            if product is None:
                product_queue.task_done()
                break
            product_id, url, online, unavailableDays, lastCheckHours, *metadata = product
            retry_attempt = int(metadata[0]) if metadata else None
            try:
                product_info = scrape_product_info(url, online, unavailableDays, include_diagnostics=True)
                captcha, provider = _captcha_details(product_info)
                if captcha:
                    product_info["skip_update"] = True
                    product_info["error"] = product_info.get("error") or f"{provider.upper()}_CAPTCHA"
                    alert_database = retry_database or DATABASE
                    notify_captcha_detected(
                        source="server_scraper",
                        provider=provider,
                        source_url=url,
                        message=str(product_info.get("error") or f"{provider.upper()}_CAPTCHA"),
                        product_id=int(product_id),
                        worker_id="server-product-worker",
                        client_context=server_client_context(
                            user_agent=(
                                "Googlebot/2.1 SEO fallback"
                                if provider == "vevor" else "server provider client"
                            )
                        ),
                        incident_key=f"server:{provider}:{product_id}:{int(time.time())}",
                        database=alert_database,
                        email_enabled=Path(alert_database).resolve() == Path(DATABASE).resolve(),
                    )
                _persist_retry_outcome(
                    product_id,
                    provider,
                    str(product_info.get("error") or "CAPTCHA"),
                    retry_attempt,
                    captcha,
                    retry_database,
                )
                _archive_unconfirmed_source(product_id, url, product_info)
                _record_crawl_history(product_id, url, product_info, retry_database)
                if product_info.get("skip_update"):
                    touch_check_date = captcha or product_info.get("error") in {
                        "AMAZON_UNCONFIRMED",
                        "VEVOR_UNCONFIRMED",
                    }
                    if touch_check_date:
                        update_product_queue.put((TOUCH_PRODUCT_UPDATED, int(time.time()), product_id))
                    preservation_detail = (
                        "data preserved, check date touched, retry remains enabled"
                        if touch_check_date
                        else "data preserved, retry remains enabled"
                    )
                    console(
                        LogLevel.WARN,
                        (
                            f"Skipping current product update for product {product_id}: "
                            f"{product_info.get('error')} ({preservation_detail}) - {url}"
                        ),
                        True,
                    )
                    if outcome_queue is not None:
                        outcome_queue.put((product_id, "captcha" if captcha else "skipped", retry_attempt is not None))
                    product_queue.task_done()
                    continue
                if product_info.get("error"):
                    product_info["price"] = 0
                    product_info["quantity"] = 0
                    product_info["online"] = 0
                    console(LogLevel.INFO, f"Error: {product_info['error']} - {url}")
                is_available = product_info["quantity"] > 0
                last_available = trackings.get(product_id)
                if last_available is None or last_available != is_available:
                    insert_tracking_queue.put((product_id, int(is_available)))
                    trackings[product_id] = is_available
                else:
                    update_tracking_queue.put((int(time.time()), product_id))
                update_product_queue.put(
                    (
                        product_info["price"],
                        product_info["quantity"],
                        product_info["title"],
                        product_info["online"],
                        int(time.time()),
                        product_id,
                    )
                )
                if outcome_queue is not None:
                    outcome_queue.put((product_id, "updated", retry_attempt is not None))
                product_queue.task_done()
            except Exception as e:
                console(LogLevel.ERROR, f"Unexpected error processing product {product_id} from URL {url}: {e}")
                try:
                    from projects.seller_workspace.services.ebay.activity import record_product_scrape_error

                    record_product_scrape_error(
                        product_id,
                        provider="unknown",
                        source_url=url,
                        result_code="WORKER_EXCEPTION",
                        http_status=None,
                        message=str(e),
                        run_id=f"worker-{product_id}-{int(time.time())}",
                        attempt=1,
                        observed_at=int(time.time()),
                        captcha=False,
                        database=retry_database,
                    )
                except Exception as audit_error:
                    console(
                        LogLevel.ERROR,
                        f"Could not audit scrape failure for product {product_id}: {audit_error}",
                    )
                if outcome_queue is not None:
                    outcome_queue.put((product_id, "error", retry_attempt is not None))
                product_queue.task_done()
                continue
    except Exception as e:
        console(LogLevel.ERROR, f"Worker thread error: {e}")
