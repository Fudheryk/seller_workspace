#!/usr/bin/env python3
import argparse
import sqlite3
import sys
from pathlib import Path
from projects.seller_workspace.core.database import connect_database

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from projects.seller_workspace.core.database import DATABASE  # noqa: E402
from projects.seller_workspace.core.url_utils import (  # noqa: E402
    INTERNAL_PRODUCT_URL_PREFIX,
    LEGACY_INTERNAL_PRODUCT_URL_PREFIXES,
)
from projects.seller_workspace.services.ebay.listing.schema import backup_sqlite_database  # noqa: E402

LEGACY_PLATFORM_DOMAIN = "michevre.chickenkiller.com"
CURRENT_PLATFORM_DOMAIN = "w3line.pro"


def migration_plan(database: str | Path) -> list[tuple[int, str, str]]:
    prefixes = tuple(LEGACY_INTERNAL_PRODUCT_URL_PREFIXES)
    conditions = " OR ".join("url LIKE ?" for _ in prefixes)
    with connect_database(database) as conn:
        rows = conn.execute(
            f"SELECT id, url FROM products WHERE {conditions} ORDER BY id",
            tuple(prefix + "%" for prefix in prefixes),
        ).fetchall()
        existing_urls = {str(row[0]) for row in conn.execute("SELECT url FROM products")}
    plan = []
    for product_id, old_url in rows:
        matching_prefix = next(prefix for prefix in prefixes if old_url.startswith(prefix))
        new_url = INTERNAL_PRODUCT_URL_PREFIX + old_url[len(matching_prefix) :]
        if new_url in existing_urls and new_url != old_url:
            raise ValueError(f"target URL already exists for product {product_id}")
        plan.append((int(product_id), str(old_url), new_url))
    return plan


def platform_domain_plan(database: str | Path) -> list[int]:
    with connect_database(database) as conn:
        target = conn.execute(
            "SELECT id FROM platforms WHERE domain = ?",
            (CURRENT_PLATFORM_DOMAIN,),
        ).fetchone()
        rows = conn.execute(
            "SELECT id FROM platforms WHERE domain = ? ORDER BY id",
            (LEGACY_PLATFORM_DOMAIN,),
        ).fetchall()
    if target and rows:
        raise ValueError("target platform domain already exists")
    return [int(row[0]) for row in rows]


def migrate(database: str | Path, backup_dir: str | Path) -> tuple[int, int, Path | None]:
    plan = migration_plan(database)
    platform_ids = platform_domain_plan(database)
    if not plan and not platform_ids:
        return 0, 0, None
    backup_path = backup_sqlite_database(database, backup_dir)
    with connect_database(database) as conn:
        cursor = conn.executemany(
            "UPDATE products SET url = ? WHERE id = ? AND url = ?",
            [(new_url, product_id, old_url) for product_id, old_url, new_url in plan],
        )
        changed = cursor.rowcount
        if changed != len(plan):
            raise RuntimeError(f"migration expected {len(plan)} updates but changed {changed}")
        platform_changed = 0
        if platform_ids:
            placeholders = ",".join("?" for _ in platform_ids)
            platform_cursor = conn.execute(
                f"UPDATE platforms SET domain = ? WHERE id IN ({placeholders}) AND domain = ?",
                (CURRENT_PLATFORM_DOMAIN, *platform_ids, LEGACY_PLATFORM_DOMAIN),
            )
            platform_changed = platform_cursor.rowcount
            if platform_changed != len(platform_ids):
                raise RuntimeError(
                    f"migration expected {len(platform_ids)} platform updates but changed {platform_changed}"
                )
    return len(plan), platform_changed, backup_path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Migrate legacy internal product URLs to HTTPS w3line.pro:2590."
    )
    parser.add_argument("--database", default=DATABASE, help="SQLite database path")
    parser.add_argument("--apply", action="store_true", help="Back up SQLite and apply the migration")
    args = parser.parse_args(argv)
    try:
        plan = migration_plan(args.database)
        platform_ids = platform_domain_plan(args.database)
        print(f"Internal product URLs to migrate: {len(plan)}")
        print(f"Internal platform domains to migrate: {len(platform_ids)}")
        if not args.apply:
            print("Dry run only; pass --apply to create a backup and update SQLite.")
            return 0
        changed, platform_changed, backup_path = migrate(
            args.database,
            PROJECT_ROOT / "backups" / "internal-product-url-migration",
        )
        print(f"Internal product URLs migrated: {changed}")
        print(f"Internal platform domains migrated: {platform_changed}")
        print(f"SQLite backup: {backup_path or 'none (nothing to migrate)'}")
        return 0
    except (sqlite3.Error, ValueError, RuntimeError) as exc:
        print(f"Migration failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
