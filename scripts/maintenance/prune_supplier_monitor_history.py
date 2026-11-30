import argparse
import json

from projects.seller_workspace.services.supplier_monitor.repository import (
    prune_supplier_monitor_history,
)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Apply the bounded Supplier Monitor history retention policy."
    )
    parser.parse_args(argv)
    pruned = prune_supplier_monitor_history()
    print(json.dumps({"pruned": pruned}, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
