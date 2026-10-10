import argparse
import json

from projects.seller_workspace.services.supplier_monitor.processor import process_pending_observations


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Apply confirmed browser supplier observations to products."
    )
    parser.add_argument("--limit", type=int, default=100)
    args = parser.parse_args(argv)
    result = process_pending_observations(limit=args.limit)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

