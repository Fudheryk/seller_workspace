import threading
import time
from dataclasses import dataclass
from queue import Queue

import projects.seller_workspace.core.lock_watch as LLW
from projects.seller_workspace.core.logging import LogLevel, console
from projects.seller_workspace.product.persistence import (
    process_insert_tracking,
    process_update_product,
    process_update_tracking,
)
from projects.seller_workspace.product.selection_repository import (
    get_products_trackings,
    get_selected_products_trackings,
    is_amazon_source_url,
)
from projects.seller_workspace.product.worker import worker
from projects.seller_workspace.services.monitor import start_monitoring_thread


@dataclass(frozen=True)
class ScrapeRunResult:
    processed_product_ids: tuple[int, ...] = ()
    captcha_product_ids: tuple[int, ...] = ()
    retry_success_product_ids: tuple[int, ...] = ()


def scrape_product_rows(products, trackings, lock_level, number_threads=8, retry_database=None):
    """Run the established worker pipeline for an already selected product batch."""

    # Amazon monitoring is browser-only.  Keep this boundary here as a final
    # guard for scheduled, manual and restock server scrape entry points.
    products = [product for product in (products or []) if not is_amazon_source_url(product[1])]
    if not products:
        return ScrapeRunResult()
    console(LogLevel.INFO, f"Products to analyze: {len(products)}")
    product_queue = Queue()
    insert_tracking_queue = Queue()
    update_tracking_queue = Queue()
    update_product_queue = Queue()
    outcome_queue = Queue()
    for product in products:
        product_queue.put(product)

    writer_threads = [
        threading.Thread(target=process_insert_tracking, args=(insert_tracking_queue,)),
        threading.Thread(target=process_update_tracking, args=(update_tracking_queue,)),
        threading.Thread(target=process_update_product, args=(update_product_queue,)),
    ]
    for thread in writer_threads:
        thread.start()

    threads = []
    for _ in range(number_threads):
        thread = threading.Thread(
            target=worker,
            args=(
                product_queue,
                trackings or {},
                insert_tracking_queue,
                update_tracking_queue,
                update_product_queue,
                lock_level,
                outcome_queue,
                retry_database,
            ),
        )
        thread.start()
        threads.append(thread)

    product_queue.join()
    for _ in range(number_threads):
        product_queue.put(None)
    for thread in threads:
        thread.join()

    insert_tracking_queue.put(None)
    update_tracking_queue.put(None)
    update_product_queue.put(None)
    for thread in writer_threads:
        thread.join()

    outcomes = []
    while not outcome_queue.empty():
        outcomes.append(outcome_queue.get_nowait())
    return ScrapeRunResult(
        processed_product_ids=tuple(sorted(product_id for product_id, _, _ in outcomes)),
        captcha_product_ids=tuple(sorted(product_id for product_id, status, _ in outcomes if status == "captcha")),
        retry_success_product_ids=tuple(
            sorted(product_id for product_id, status, is_retry in outcomes if is_retry and status == "updated")
        ),
    )


def scrape_selected_products(
    shop_ids=None,
    retry_attempts=None,
    number_threads=8,
    *,
    product_ids=None,
    database=None,
):
    database_kwargs = {"database": database} if database is not None else {}
    products, trackings = get_selected_products_trackings(
        shop_ids,
        retry_attempts,
        product_ids,
        **database_kwargs,
    )
    return scrape_product_rows(
        products,
        trackings,
        LLW.LOCK_SHOP_SCRAP,
        number_threads,
        retry_database=database,
    )


def scrap_products(shop_id=None, type=None, is_test_mode=False, number_threads=8):
    lock_level = LLW.LOCK_SHOP_SCRAP if shop_id else LLW.LOCK_DAILY_SCRAP
    start_monitoring_thread(lock_level, shop_id)
    start_time = time.time()
    products = None
    result = ScrapeRunResult()
    try:
        products, trackings = get_products_trackings(shop_id, type, is_test_mode)
        if products:
            result = scrape_product_rows(products, trackings, lock_level, number_threads)
    except Exception as e:
        console(LogLevel.INFO, f"An error occured: {e}")

    execution_time = time.time() - start_time
    if products:
        time_per_product = round(execution_time / len(products), 3)
        console(LogLevel.INFO, f"Script execution time: {round(execution_time, 3)} seconds")
        console(LogLevel.INFO, f"Average time per product: {time_per_product} seconds")
        console(LogLevel.INFO, f"{len(products)} products analyzed")
    else:
        console(LogLevel.INFO, "No products analyzed")
    return result if products else ScrapeRunResult()
