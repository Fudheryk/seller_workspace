from __future__ import annotations

import csv
import gzip
import io
import json
import re
import sqlite3
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import ijson

from projects.seller_workspace.core.database import DATABASE, connect_database
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.taxonomy.repository import (
    CategoryTreeMetadata, TaxonomyCategoryRecord, TaxonomyRepository,
)
from projects.seller_workspace.services.ebay.taxonomy.resolver import _parse_category_aspects

COUNTRY_ORIGIN_NAMES = frozenset({"pays d'origine", "ursprungsland", "country of origin"})
_CATEGORY_ASPECTS_PATTERN = re.compile(r'"categoryAspects"\s*:\s*\[')
_TREE_ID_PATTERN = re.compile(r'"categoryTreeId"\s*:\s*"([^"\\]+)"')
_TREE_VERSION_PATTERN = re.compile(r'"categoryTreeVersion"\s*:\s*"([^"\\]+)"')


def parse_complete_category_tree(payload: dict) -> tuple[str, str, tuple[TaxonomyCategoryRecord, ...]]:
    tree_id = str(payload.get("categoryTreeId") or "").strip()
    version = str(payload.get("categoryTreeVersion") or "").strip()
    root = payload.get("rootCategoryNode")
    if not tree_id or not version or not isinstance(root, dict):
        raise ListingContractError("complete Taxonomy tree response is invalid")
    records: list[TaxonomyCategoryRecord] = []

    def visit(node: dict, parent_id: str | None, parents: tuple[str, ...]) -> None:
        category = node.get("category")
        if not isinstance(category, dict):
            return
        category_id = str(category.get("categoryId") or "").strip()
        name = str(category.get("categoryName") or "").strip()
        if not category_id or not name:
            return
        children = node.get("childCategoryTreeNodes")
        children = children if isinstance(children, list) else []
        path = (*parents, name)
        records.append(TaxonomyCategoryRecord(
            category_id, parent_id, name, path,
            int(node.get("categoryTreeNodeLevel") or len(parents)), not children,
        ))
        for child in children:
            if isinstance(child, dict):
                visit(child, category_id, path)

    visit(root, None, ())
    return tree_id, version, tuple(records)


def store_complete_tree(
    marketplace_id: str,
    payload: dict,
    *,
    database: str | Path = DATABASE,
) -> tuple[str, int]:
    tree_id, version, records = parse_complete_category_tree(payload)
    repository = TaxonomyRepository(database)
    now = int(time.time())
    repository.save_tree_metadata(CategoryTreeMetadata(marketplace_id, tree_id, version, now))
    repository.replace_complete_tree_categories(marketplace_id, version, records, now)
    return version, len(records)


def import_bulk_category_aspects(
    marketplace_id: str,
    payload_path: str | Path,
    *,
    database: str | Path = DATABASE,
) -> dict[str, int | str]:
    """Validate and atomically import one complete fetchItemAspects payload.

    Parsing writes to a disposable SQLite staging file.  The application
    database is touched only after the complete payload has been validated.
    """

    tree_id, version = _read_bulk_header(payload_path)
    with connect_database(database) as conn:
        expected = conn.execute(
            "SELECT categoryTreeId,categoryTreeVersion FROM ebayTaxonomyTrees WHERE marketplaceId=?",
            (marketplace_id,),
        ).fetchone()
    if not expected:
        raise ListingContractError(f"no Taxonomy tree metadata for {marketplace_id}")
    if (tree_id, version) != (str(expected[0]), str(expected[1])):
        raise ListingContractError(
            f"bulk Taxonomy payload tree/version {tree_id}/{version} does not match "
            f"{expected[0]}/{expected[1]}"
        )

    handle = tempfile.NamedTemporaryFile(prefix="ebay-taxonomy-stage-", suffix=".sqlite", delete=False)
    stage_path = Path(handle.name)
    handle.close()
    cached_at = int(time.time())
    category_count = 0
    aspect_count = 0
    values_json_cache: dict[tuple[str, ...], str] = {}
    try:
        stage = sqlite3.connect(stage_path)
        try:
            stage.executescript("""
                PRAGMA journal_mode=OFF;
                PRAGMA synchronous=OFF;
                CREATE TABLE aspects (
                    categoryId TEXT NOT NULL, name TEXT NOT NULL, required INTEGER NOT NULL,
                    usage TEXT NOT NULL, dataType TEXT NOT NULL, mode TEXT NOT NULL,
                    cardinality TEXT NOT NULL, maxLength INTEGER NOT NULL,
                    allowedValuesJson TEXT NOT NULL, variationSpecific INTEGER NOT NULL,
                    PRIMARY KEY(categoryId,name)
                );
                CREATE TABLE caches (categoryId TEXT PRIMARY KEY);
            """)
            for entry in _iter_bulk_category_aspects(payload_path):
                category = entry.get("category")
                if not isinstance(category, dict):
                    raise ListingContractError("bulk Taxonomy categoryAspects entry is missing category")
                category_id = str(category.get("categoryId") or "").strip()
                if not category_id:
                    raise ListingContractError("bulk Taxonomy category is missing categoryId")
                try:
                    stage.execute("INSERT INTO caches(categoryId) VALUES (?)", (category_id,))
                except sqlite3.IntegrityError as exc:
                    raise ListingContractError(f"bulk Taxonomy category is duplicated: {category_id}") from exc
                parsed = _parse_category_aspects({"aspects": entry.get("aspects")})
                rows = []
                for aspect in parsed:
                    allowed_values = aspect.definition.allowed_values
                    encoded_values = values_json_cache.get(allowed_values)
                    if encoded_values is None:
                        encoded_values = json.dumps(list(allowed_values), ensure_ascii=False)
                        values_json_cache[allowed_values] = encoded_values
                    rows.append((
                        category_id, aspect.definition.name, int(aspect.definition.required),
                        aspect.usage, aspect.data_type, aspect.definition.mode,
                        aspect.definition.cardinality, aspect.definition.max_length,
                        encoded_values, int(aspect.variation_specific),
                    ))
                stage.executemany("INSERT INTO aspects VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
                category_count += 1
                aspect_count += len(rows)
            if category_count == 0:
                raise ListingContractError("bulk Taxonomy payload contains no category aspects")
            stage.commit()
        finally:
            stage.close()

        with connect_database(database) as conn:
            conn.execute("ATTACH DATABASE ? AS taxonomy_stage", (str(stage_path),))
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    "DELETE FROM ebayTaxonomyCategoryAspects WHERE marketplaceId=? AND categoryTreeVersion=?",
                    (marketplace_id, version),
                )
                conn.execute(
                    "DELETE FROM ebayTaxonomyAspectCaches WHERE marketplaceId=? AND categoryTreeVersion=?",
                    (marketplace_id, version),
                )
                conn.execute(
                    """INSERT INTO ebayTaxonomyCategoryAspects (
                           marketplaceId,categoryId,categoryTreeVersion,name,required,usage,dataType,
                           mode,cardinality,maxLength,allowedValuesJson,variationSpecific,cachedAt
                       ) SELECT ?,categoryId,?,name,required,usage,dataType,mode,cardinality,maxLength,
                                allowedValuesJson,variationSpecific,?
                           FROM taxonomy_stage.aspects""",
                    (marketplace_id, version, cached_at),
                )
                conn.execute(
                    """INSERT INTO ebayTaxonomyAspectCaches (
                           marketplaceId,categoryId,categoryTreeVersion,cachedAt
                       ) SELECT ?,categoryId,?,? FROM taxonomy_stage.caches""",
                    (marketplace_id, version, cached_at),
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.execute("DETACH DATABASE taxonomy_stage")
    finally:
        stage_path.unlink(missing_ok=True)
    return {
        "marketplace": marketplace_id,
        "tree_id": tree_id,
        "tree_version": version,
        "categories": category_count,
        "aspects": aspect_count,
        "unique_allowed_value_sets": len(values_json_cache),
    }


def has_complete_aspect_reference(
    marketplace_id: str,
    *,
    database: str | Path = DATABASE,
) -> bool:
    with connect_database(database) as conn:
        row = conn.execute(
            """SELECT
                   (SELECT COUNT(*) FROM ebayTaxonomyCategories c
                     WHERE c.marketplaceId=t.marketplaceId
                       AND c.categoryTreeVersion=t.categoryTreeVersion AND c.leaf=1),
                   (SELECT COUNT(*) FROM ebayTaxonomyAspectCaches a
                     WHERE a.marketplaceId=t.marketplaceId
                       AND a.categoryTreeVersion=t.categoryTreeVersion)
                 FROM ebayTaxonomyTrees t WHERE t.marketplaceId=?""",
            (marketplace_id,),
        ).fetchone()
    return bool(row and int(row[0]) > 0 and int(row[1]) >= int(row[0]))


def _open_bulk_payload(path: str | Path, *, binary: bool = False):
    source = Path(path)
    with source.open("rb") as handle:
        magic = handle.read(2)
    raw = gzip.open(source, "rb") if magic == b"\x1f\x8b" else source.open("rb")
    return raw if binary else io.TextIOWrapper(raw, encoding="utf-8")


def _read_bulk_header(path: str | Path) -> tuple[str, str]:
    prefix = ""
    with _open_bulk_payload(path) as handle:
        while len(prefix) < 1024 * 1024:
            chunk = handle.read(64 * 1024)
            if not chunk:
                break
            prefix += chunk
            if _CATEGORY_ASPECTS_PATTERN.search(prefix):
                break
    tree_id = _TREE_ID_PATTERN.search(prefix)
    version = _TREE_VERSION_PATTERN.search(prefix)
    if not tree_id or not version or not _CATEGORY_ASPECTS_PATTERN.search(prefix):
        raise ListingContractError("bulk Taxonomy payload header is invalid")
    return tree_id.group(1), version.group(1)


def _iter_bulk_category_aspects(path: str | Path):
    with _open_bulk_payload(path, binary=True) as handle:
        try:
            for value in ijson.items(handle, "categoryAspects.item"):
                if not isinstance(value, dict):
                    raise ListingContractError(
                        "bulk Taxonomy categoryAspects entry must be an object"
                    )
                yield value
        except ijson.JSONError as exc:
            raise ListingContractError(
                "bulk Taxonomy categoryAspects JSON is malformed or truncated"
            ) from exc


def export_taxonomy_reference(
    marketplace_id: str,
    output_dir: str | Path,
    *,
    database: str | Path = DATABASE,
) -> dict[str, int | str]:
    target = Path(output_dir)
    target.mkdir(parents=True, exist_ok=True)
    with connect_database(database) as conn:
        tree = conn.execute(
            "SELECT categoryTreeId,categoryTreeVersion,checkedAt FROM ebayTaxonomyTrees WHERE marketplaceId=?",
            (marketplace_id,),
        ).fetchone()
        if not tree:
            raise ListingContractError(f"no Taxonomy tree metadata for {marketplace_id}")
        version = str(tree[1])
        categories = conn.execute(
            """SELECT categoryId,parentCategoryId,name,pathJson,level,leaf
                 FROM ebayTaxonomyCategories
                WHERE marketplaceId=? AND categoryTreeVersion=? ORDER BY pathJson""",
            (marketplace_id, version),
        ).fetchall()
        aspects = conn.execute(
            """SELECT categoryId,name,required,usage,dataType,mode,cardinality,maxLength,
                      variationSpecific,allowedValuesJson
                 FROM ebayTaxonomyCategoryAspects
                WHERE marketplaceId=? AND categoryTreeVersion=?
                ORDER BY categoryId,required DESC,name""",
            (marketplace_id, version),
        ).fetchall()
        source_state = conn.execute(
            """SELECT
                   COALESCE((SELECT MAX(cachedAt) FROM ebayTaxonomyCategories
                              WHERE marketplaceId=? AND categoryTreeVersion=?),0),
                   COALESCE((SELECT MAX(cachedAt) FROM ebayTaxonomyCategoryAspects
                              WHERE marketplaceId=? AND categoryTreeVersion=?),0),
                   COALESCE((SELECT COUNT(*) FROM ebayTaxonomyAspectCaches
                              WHERE marketplaceId=? AND categoryTreeVersion=?),0)""",
            (marketplace_id, version, marketplace_id, version, marketplace_id, version),
        ).fetchone()
    source_signature = ":".join(map(str, (
        version, len(categories), len(aspects), source_state[0], source_state[1], source_state[2],
    )))
    metadata_path = target / "metadata.json"
    required_outputs = (
        target / "categories.csv", target / "aspects.csv", target / "aspect_values.csv", metadata_path,
    )
    if all(path.exists() for path in required_outputs):
        try:
            previous = json.loads(metadata_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            previous = {}
        if previous.get("source_signature") == source_signature:
            return {**previous, "reused": True}
    _write_categories(target / "categories.csv", marketplace_id, version, categories)
    _write_aspects(target / "aspects.csv", marketplace_id, version, aspects)
    value_count = _write_values(
        target / "aspect_values.csv", marketplace_id, version, aspects,
        shared_directory=target,
    )
    leaf_count = sum(bool(row[5]) for row in categories)
    covered = len({str(row[0]) for row in aspects})
    metadata = {
        "marketplace": marketplace_id, "tree_id": str(tree[0]), "tree_version": version,
        "categories": len(categories), "leaf_categories": leaf_count,
        "leaf_categories_with_aspects": covered, "aspects": len(aspects),
        "allowed_values": value_count, "complete_aspect_coverage": covered == leaf_count,
        "source_signature": source_signature,
        "generated_at": int(time.time()),
    }
    metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    return metadata


def export_category_pack(
    marketplace_id: str,
    category_id: str,
    output_dir: str | Path,
    *,
    old_category_id: str | None = None,
    database: str | Path = DATABASE,
) -> Path:
    target = Path(output_dir)
    target.mkdir(parents=True, exist_ok=True)
    with connect_database(database) as conn:
        version_row = conn.execute(
            "SELECT categoryTreeVersion FROM ebayTaxonomyTrees WHERE marketplaceId=?", (marketplace_id,)
        ).fetchone()
        if not version_row:
            raise ListingContractError("marketplace Taxonomy is not initialized")
        version = str(version_row[0])
        category = conn.execute(
            """SELECT name,pathJson,leaf FROM ebayTaxonomyCategories
                WHERE marketplaceId=? AND categoryTreeVersion=? AND categoryId=?""",
            (marketplace_id, version, category_id),
        ).fetchone()
        if not category or not bool(category[2]):
            raise ListingContractError(f"category {category_id} is unknown or is not a leaf")
        rows = conn.execute(
            """SELECT name,required,usage,dataType,mode,cardinality,maxLength,allowedValuesJson
                 FROM ebayTaxonomyCategoryAspects
                WHERE marketplaceId=? AND categoryTreeVersion=? AND categoryId=?
                ORDER BY required DESC,name""",
            (marketplace_id, version, category_id),
        ).fetchall()
        old_names: set[str] = set()
        if old_category_id:
            old_names = {str(row[0]).casefold() for row in conn.execute(
                """SELECT name FROM ebayTaxonomyCategoryAspects
                    WHERE marketplaceId=? AND categoryTreeVersion=? AND categoryId=?""",
                (marketplace_id, version, old_category_id),
            )}
    path = target / f"{marketplace_id}__{category_id}__recategorisation.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, delimiter=";")
        writer.writerow(["marketplace","nouvelle_categorie_id","nouvelle_categorie","chemin","champ",
                         "statut","type","mode","cardinalite","max","present_ancienne_categorie",
                         "valeur_actuelle","valeur_proposee","decision_audit"])
        for row in rows:
            writer.writerow([marketplace_id, category_id, category[0], " > ".join(json.loads(category[1])),
                             row[0], "OBLIGATOIRE" if row[1] else str(row[2]), row[3], row[4], row[5],
                             row[6], "OUI" if str(row[0]).casefold() in old_names else "NON", "", "", ""])
    return path


def _writer(path: Path, header: list[str]):
    handle = path.open("w", encoding="utf-8-sig", newline="")
    writer = csv.writer(handle, delimiter=";")
    writer.writerow(header)
    return handle, writer


def _write_categories(path, marketplace, version, rows):
    handle, writer = _writer(path, ["marketplace","version","categorie_id","parent_id","nom","chemin","niveau","feuille"])
    with handle:
        for row in rows:
            writer.writerow([marketplace,version,row[0],row[1] or "",row[2]," > ".join(json.loads(row[3])),row[4],"OUI" if row[5] else "NON"])


def _write_aspects(path, marketplace, version, rows):
    handle, writer = _writer(path, ["marketplace","version","categorie_id","champ","obligatoire","usage","type","mode","cardinalite","max","variations","nombre_valeurs"])
    with handle:
        for row in rows:
            writer.writerow([marketplace,version,*row[:8],"OUI" if row[8] else "NON",len(json.loads(row[9]))])


def _write_values(path, marketplace, version, rows, *, shared_directory: Path):
    handle, writer = _writer(path, [
        "marketplace","version","categorie_id","champ","fichier_valeurs_autorisees",
        "index","valeur_autorisee",
    ])
    count = 0
    shared_country_values: set[str] = set()
    shared_country_name = ""
    with handle:
        for row in rows:
            if str(row[1]).strip().casefold() in COUNTRY_ORIGIN_NAMES:
                shared_country_name = str(row[1])
                shared_country_values.update(str(value) for value in json.loads(row[9]))
                writer.writerow([
                    marketplace, version, row[0], row[1],
                    f"{marketplace}__pays-origine__valeurs-autorisees.csv", "", "",
                ])
                continue
            for index, value in enumerate(json.loads(row[9]), 1):
                writer.writerow([marketplace,version,row[0],row[1],"",index,value]); count += 1
    if shared_country_values:
        shared = shared_directory / f"{marketplace}__pays-origine__valeurs-autorisees.csv"
        handle, writer = _writer(shared, ["marketplace", "champ", "index", "valeur_autorisee"])
        with handle:
            for index, value in enumerate(sorted(shared_country_values, key=str.casefold), 1):
                writer.writerow([marketplace, shared_country_name, index, value])
        count += len(shared_country_values)
    return count
