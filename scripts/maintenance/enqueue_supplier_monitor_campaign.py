from __future__ import annotations

import argparse
import json

from projects.seller_workspace.services.supplier_monitor.repository import enqueue_vevor_campaign, queue_summary


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Queue a complete supplier-monitor verification campaign."
    )
    parser.add_argument("--provider", choices=("vevor",), required=True)
    args = parser.parse_args()
    inserted = enqueue_vevor_campaign()
    print(json.dumps({"provider": args.provider, "inserted": inserted, "queue": queue_summary()}))


if __name__ == "__main__":
    main()
