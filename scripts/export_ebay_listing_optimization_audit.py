#!/usr/bin/env python3
"""Export one optimization campaign with exact GPT prompts/responses for review."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from projects.seller_workspace.core.database import DATABASE
from projects.seller_workspace.services.ebay.listing.optimization_campaign import (
    get_campaign,
    list_analysis_interactions,
    list_campaign_proposals,
)


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("campaign_id", type=int)
    parser.add_argument("--database", type=Path, default=Path(DATABASE))
    parser.add_argument("--output", type=Path)
    return parser.parse_args()


def _all_pages(loader, campaign_id: int, database: Path) -> list[dict]:
    values = []
    offset = 0
    while True:
        page = loader(campaign_id, limit=500, offset=offset, database=database)
        values.extend(page["items"])
        offset += len(page["items"])
        if offset >= page["total"] or not page["items"]:
            return values


def main() -> int:
    args = _arguments()
    campaign = get_campaign(args.campaign_id, database=args.database)
    interactions = _all_pages(list_analysis_interactions, args.campaign_id, args.database)
    proposals = _all_pages(list_campaign_proposals, args.campaign_id, args.database)
    output = args.output or (
        PROJECT_ROOT / "projects" / "seller_workspace" / "exports" /
        f"ebay-listing-optimization-audit-campaign-{args.campaign_id}-"
        f"{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(
            {
                "exportedAt": datetime.now().astimezone().isoformat(),
                "campaign": campaign,
                "interactions": interactions,
                "proposals": proposals,
            },
            ensure_ascii=False,
            indent=2,
        ) + "\n",
        encoding="utf-8",
    )
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
