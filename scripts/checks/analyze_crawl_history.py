#!/usr/bin/env python3
import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from projects.seller_workspace.product.crawl_history import reliability_report


def main(argv=None):
    parser = argparse.ArgumentParser(description="Analyse la fiabilité des crawls récents.")
    parser.add_argument("--days", type=int, default=31, help="Fenêtre d'analyse en jours (défaut: 31)")
    parser.add_argument("--product-id", type=int, help="Limiter l'analyse à un produit")
    args = parser.parse_args(argv)
    print(json.dumps(reliability_report(args.days, args.product_id), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
