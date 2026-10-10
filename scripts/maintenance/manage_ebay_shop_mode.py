#!/usr/bin/env python3
"""Select the API or NO API/CSV enrollment path for one internal shop."""

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from projects.seller_workspace.core.database import DATABASE  # noqa: E402
from projects.seller_workspace.services.ebay.accounts import get_shop_connection  # noqa: E402
from projects.seller_workspace.services.ebay.shop_mode import (  # noqa: E402
    configure_shop_integration_mode,
    get_shop_integration_mode,
)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Display or configure a shop's eBay enrollment mode (API or manual CSV)."
    )
    parser.add_argument("command", choices=("status", "configure"))
    parser.add_argument("--shop-id", type=int, required=True)
    parser.add_argument("--mode", choices=("api", "manual_csv"))
    parser.add_argument("--confirm")
    parser.add_argument("--database", default=DATABASE)
    args = parser.parse_args(argv)
    connection = get_shop_connection(args.shop_id, database=args.database)
    if args.command == "configure":
        if not args.mode:
            parser.error("configure requires --mode")
        expected = f"SET-EBAY-MODE-{args.shop_id}-{args.mode.upper().replace('_', '-')}"
        if args.confirm != expected:
            parser.error(f"configure requires --confirm {expected}")
        if args.mode == "manual_csv" and connection and connection.enabled:
            parser.error(
                "disable eBay API updates with manage_ebay_oauth.py deactivate "
                "before selecting manual_csv"
            )
        try:
            configured = configure_shop_integration_mode(
                args.shop_id, args.mode, database=args.database
            )
        except ValueError as exc:
            parser.error(str(exc))
        print(f"Shop {args.shop_id}: enrollment mode set to {configured.mode}")
    mode = get_shop_integration_mode(
        args.shop_id,
        has_oauth_connection=connection is not None,
        database=args.database,
    )
    print(f"Enrollment mode: {mode.mode}")
    print(f"Explicitly configured: {'yes' if mode.explicitly_configured else 'no (inferred)'}")
    print(f"OAuth connected: {'yes' if connection is not None else 'no'}")
    print(f"API updates enabled: {'yes' if connection and connection.enabled else 'no'}")
    if mode.mode == "manual_csv":
        print("Product roster: Seller Hub CSV import, one marketplace per import")
        print("Price/stock updates: generated CSV export")
    elif connection is None:
        print("Next step: complete seller OAuth consent")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
