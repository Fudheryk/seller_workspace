#!/usr/bin/env python3
from __future__ import annotations

import argparse

from projects.seller_workspace.core.database import DATABASE
from projects.seller_workspace.services.onbuy.schema import initialize_onbuy_schema


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Install additive marketplace and OnBuy tables in Seller Workspace."
    )
    parser.add_argument("--database", default=DATABASE)
    args = parser.parse_args()
    initialize_onbuy_schema(args.database)
    print("Marketplace/OnBuy schema initialized.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
