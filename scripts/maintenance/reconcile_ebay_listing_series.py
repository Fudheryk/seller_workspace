#!/usr/bin/env python3
"""Install and backfill the durable eBay listing identity layer."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from projects.seller_workspace.core.database import DATABASE, connect_database  # noqa: E402
from projects.seller_workspace.services.ebay.listing_series import (  # noqa: E402
    backfill_listing_series,
    initialize_listing_series_schema,
)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Reconcile eBay Item IDs by shop, product and marketplace."
    )
    parser.add_argument("--database", default=DATABASE)
    args = parser.parse_args(argv)
    database = Path(args.database)
    initialize_listing_series_schema(database)
    result = backfill_listing_series(database=database)
    with connect_database(database) as conn:
        series = int(conn.execute("SELECT COUNT(*) FROM ebayListingSeries").fetchone()[0])
        members = int(conn.execute("SELECT COUNT(*) FROM ebayListingSeriesMembers").fetchone()[0])
        conflicts = int(conn.execute(
            "SELECT COUNT(*) FROM ebayListingSeries WHERE reconciliationState='conflict'"
        ).fetchone()[0])
    print(
        f"known={result['known']} created={result['created']} existing={result['existing']} "
        f"series={series} members={members} conflicts={conflicts}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
