#!/usr/bin/env python3
"""Synchronize live eBay listings, then optionally start a resumable AI review campaign."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def _load_env(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env(PROJECT_ROOT / "projects" / "infra" / ".env")

from projects.seller_workspace.core.database import DATABASE
from projects.seller_workspace.services.ebay.listing.optimization_campaign import (
    create_optimization_campaign,
    get_latest_campaign,
    plan_optimization_campaign,
)
from projects.seller_workspace.services.ebay.listing.optimization_source import (
    synchronize_shop_optimization_source,
)


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("shop_id", type=int, help="internal shop ID")
    parser.add_argument("--database", type=Path, default=Path(DATABASE))
    parser.add_argument("--page-size", type=int, default=100)
    parser.add_argument("--max-fallback", type=int, default=25)
    parser.add_argument("--start-campaign", action="store_true")
    parser.add_argument("--plan", action="store_true", help="preview the selected scope")
    parser.add_argument("--mode", choices=("incremental", "full"), default="incremental")
    parser.add_argument("--stale-after-days", type=int, default=183)
    parser.add_argument("--stale-limit", type=int, default=100)
    parser.add_argument("--model-name", help="exact model label, required with --start-campaign")
    parser.add_argument("--prompt-version", default="listing-optimization-v10-incremental-scope")
    parser.add_argument("--categories-per-lot", type=int, default=10)
    parser.add_argument("--listings-per-prompt", type=int, default=10)
    return parser.parse_args()


def main() -> int:
    args = _arguments()
    if args.start_campaign and not str(args.model_name or "").strip():
        raise SystemExit("--model-name is required with --start-campaign")
    if args.start_campaign or args.plan:
        latest = get_latest_campaign(args.shop_id, database=args.database)
        if latest and latest["status"] in {"queued", "running", "review", "applying"}:
            raise SystemExit(
                f"campaign {latest['id']} is still active; source snapshot was not replaced"
            )
    print(f"Synchronisation eBay du shop {args.shop_id}…", flush=True)
    result = synchronize_shop_optimization_source(
        args.shop_id,
        page_size=args.page_size,
        max_fallback=args.max_fallback,
        database=args.database,
        progress=lambda index, total: (
            print(f"  {index}/{total} préparées", flush=True)
            if index == total or index % 250 == 0 else None
        ),
    )
    print(
        f"Source à jour: {result['listingCount']} annonces; "
        f"{result['newDocuments']} contenus nouveaux, {result['reusedDocuments']} réutilisés; "
        f"GetItem unitaires: {result['getItemFallbackCount']}.",
        flush=True,
    )
    plan = None
    if args.plan or args.start_campaign:
        plan = plan_optimization_campaign(
            args.shop_id, mode=args.mode, prompt_version=args.prompt_version,
            stale_after_days=args.stale_after_days, stale_limit=args.stale_limit,
            database=args.database,
        )
        counts = plan["selectionStats"]
        print(
            f"Plan {plan['mode']}: {plan['candidateCount']}/{plan['sourceListingCount']} à traiter "
            f"(nouveaux={counts['NEW']}, modifiés={counts['CHANGED']}, "
            f"à reprendre={counts['RETRYABLE']}, périmés={counts['STALE']}, "
            f"socle={counts['BASELINE']}, à jour={counts['UP_TO_DATE']}).",
            flush=True,
        )
    if args.start_campaign:
        assert plan is not None
        if not plan["candidateCount"]:
            if plan["blockedCount"]:
                print(
                    f"Aucune campagne créée: {plan['blockedCount']} annonce(s) bloquée(s), "
                    "aucun candidat retraitable avec cette version.",
                    flush=True,
                )
            else:
                print("Catalogue à jour: aucune campagne créée.", flush=True)
            return 0
        campaign = create_optimization_campaign(
            args.shop_id,
            args.model_name,
            prompt_version=args.prompt_version,
            category_batch_size=args.categories_per_lot,
            listing_batch_size=args.listings_per_prompt,
            mode=args.mode,
            stale_after_days=args.stale_after_days,
            stale_limit=args.stale_limit,
            database=args.database,
        )
        print(
            f"Campagne #{campaign['id']}: {campaign['totalListings']} annonces, "
            f"{campaign['totalCategories']} catégories, {campaign['totalMacroLots']} lots, "
            f"{campaign['totalPromptBatches']} prompts.",
            flush=True,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
