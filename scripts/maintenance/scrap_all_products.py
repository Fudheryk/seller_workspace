import argparse
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
os.chdir(PROJECT_ROOT)

import projects.seller_workspace.core.lock_watch as LLW  # noqa: E402
import projects.seller_workspace.product.persistence as product_persistence  # noqa: E402
from projects.seller_workspace.product.runner import scrap_products  # noqa: E402


def run_daily_scrap(is_test_mode=False, product_type=None):
    if not (not LLW.check_existing_lock(LLW.LOCK_DAILY_SCRAP) and LLW.create_lock(LLW.LOCK_DAILY_SCRAP, "start")):
        return 1

    try:
        if is_test_mode:
            product_persistence.BATCH_SIZE = 5
        scrap_products(None, product_type, is_test_mode, number_threads=1 if is_test_mode else 6)
        return 0
    finally:
        LLW.remove_lock(LLW.LOCK_DAILY_SCRAP)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Scrap products.")
    parser.add_argument("--test", action="store_true", help="Enable test mode")
    parser.add_argument("--product_type", default=None, help="Type of product")
    parser.add_argument("-v", "--verbose", action="store_false", help="Enable verbose mode")

    args = parser.parse_args(argv)
    return run_daily_scrap(is_test_mode=args.test, product_type=args.product_type)


if __name__ == "__main__":
    raise SystemExit(main())
