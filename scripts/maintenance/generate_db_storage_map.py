#!/usr/bin/env python3
from __future__ import annotations

import argparse
import ast
import hashlib
import re
import sqlite3
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path("/home/frederic/project")
DEFAULT_DB = ROOT / "projects/seller_workspace/data/database.db"
DEFAULT_STORAGE_MAP = ROOT / "docs/DB_STORAGE_MAP.md"
DEFAULT_DEP_MAP = ROOT / "docs/DB_DEPENDENCY_MAP.md"

EXCLUDED_PARTS = {
    ".git", ".venv", "__pycache__", ".pytest_cache",
    "node_modules", "runtime", "logs", "data",
}

SOURCE_EXTENSIONS = {
    ".py", ".sql", ".sh", ".html", ".htm", ".jinja", ".jinja2",
    ".service", ".timer", ".cron", ".yaml", ".yml", ".json",
}

TIME_COLUMNS = {
    "created", "updated", "observedAt", "receivedAt", "completedAt",
    "appliedAt", "capturedAt", "publishedAt", "activatedAt",
    "rejectedAt", "lastSyncedAt",
}

HEAVY_TYPES = ("TEXT", "CHAR", "CLOB", "BLOB", "JSON")


@dataclass
class FileInfo:
    path: Path
    rel: Path
    text: str
    function_ranges: list[tuple[int, int, str]]


def connect_readonly(db: Path) -> sqlite3.Connection:
    uri = f"file:{db}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def human_mb(n: int | float) -> float:
    return round(float(n or 0) / 1048576.0, 2)


def table_names(conn: sqlite3.Connection) -> list[str]:
    return [
        r[0]
        for r in conn.execute(
            '''
            SELECT name
            FROM sqlite_master
            WHERE type='table'
              AND name NOT LIKE 'sqlite_%'
            ORDER BY name
            '''
        )
    ]


def dbstat_sizes(conn: sqlite3.Connection) -> dict[str, int]:
    return {
        r[0]: int(r[1] or 0)
        for r in conn.execute(
            '''
            SELECT name, SUM(pgsize)
            FROM dbstat
            GROUP BY name
            '''
        )
    }


def index_bytes_for_table(
    conn: sqlite3.Connection,
    table: str,
    sizes: dict[str, int],
) -> int:
    indexes = [r[1] for r in conn.execute(f'PRAGMA index_list("{table}")')]
    return sum(sizes.get(idx, 0) for idx in indexes)


def display_timestamp(conn: sqlite3.Connection, value):
    if value is None:
        return ""
    if isinstance(value, (int, float)) and 946684800 <= value <= 4102444800:
        return conn.execute(
            "SELECT datetime(?,'unixepoch')",
            (value,),
        ).fetchone()[0] or str(value)
    return str(value)


def collect_db_inventory(db: Path) -> dict:
    with connect_readonly(db) as conn:
        tables = table_names(conn)
        sizes = dbstat_sizes(conn)

        rows = []
        heavy_columns = []
        ages = []
        outgoing = defaultdict(list)
        incoming = defaultdict(list)

        for table in tables:
            count = conn.execute(
                f'SELECT COUNT(*) FROM "{table}"'
            ).fetchone()[0]

            table_bytes = sizes.get(table, 0)
            index_bytes = index_bytes_for_table(conn, table, sizes)
            avg_row = (table_bytes / count) if count else 0

            rows.append(
                {
                    "table": table,
                    "rows": count,
                    "table_bytes": table_bytes,
                    "index_bytes": index_bytes,
                    "total_bytes": table_bytes + index_bytes,
                    "avg_row_bytes": avg_row,
                }
            )

            columns = conn.execute(
                f'PRAGMA table_info("{table}")'
            ).fetchall()

            column_names = {c[1] for c in columns}

            for col in columns:
                name = col[1]
                declared_type = (col[2] or "").upper()

                if any(t in declared_type for t in HEAVY_TYPES):
                    try:
                        total, avg, maximum = conn.execute(
                            f'''
                            SELECT
                                SUM(LENGTH("{name}")),
                                AVG(LENGTH("{name}")),
                                MAX(LENGTH("{name}"))
                            FROM "{table}"
                            '''
                        ).fetchone()
                    except sqlite3.DatabaseError:
                        continue

                    total = int(total or 0)
                    if total:
                        heavy_columns.append(
                            {
                                "table": table,
                                "column": name,
                                "type": declared_type,
                                "total_bytes": total,
                                "avg_bytes": float(avg or 0),
                                "max_bytes": int(maximum or 0),
                            }
                        )

            for col in sorted(column_names & TIME_COLUMNS):
                try:
                    mn, mx, populated = conn.execute(
                        f'''
                        SELECT MIN("{col}"), MAX("{col}"), COUNT("{col}")
                        FROM "{table}"
                        '''
                    ).fetchone()
                except sqlite3.DatabaseError:
                    continue

                if populated:
                    ages.append(
                        {
                            "table": table,
                            "column": col,
                            "rows": populated,
                            "oldest": display_timestamp(conn, mn),
                            "newest": display_timestamp(conn, mx),
                        }
                    )

            for fk in conn.execute(f'PRAGMA foreign_key_list("{table}")'):
                parent = fk[2]
                child_col = fk[3]
                parent_col = fk[4]
                on_update = fk[5]
                on_delete = fk[6]

                outgoing[table].append(
                    {
                        "child_col": child_col,
                        "parent": parent,
                        "parent_col": parent_col,
                        "on_update": on_update,
                        "on_delete": on_delete,
                    }
                )
                incoming[parent].append(
                    {
                        "child": table,
                        "child_col": child_col,
                        "parent_col": parent_col,
                        "on_delete": on_delete,
                    }
                )

        pragmas = {}
        for name in (
            "page_size",
            "page_count",
            "freelist_count",
            "auto_vacuum",
            "journal_mode",
        ):
            pragmas[name] = conn.execute(f"PRAGMA {name}").fetchone()[0]

        fk_check = list(conn.execute("PRAGMA foreign_key_check"))

    return {
        "rows": sorted(rows, key=lambda x: x["total_bytes"], reverse=True),
        "heavy_columns": sorted(
            heavy_columns,
            key=lambda x: x["total_bytes"],
            reverse=True,
        ),
        "ages": ages,
        "outgoing": dict(outgoing),
        "incoming": dict(incoming),
        "pragmas": pragmas,
        "fk_check": fk_check,
        "db_size": db.stat().st_size if db.exists() else 0,
        "wal_size": Path(str(db) + "-wal").stat().st_size
        if Path(str(db) + "-wal").exists()
        else 0,
        "shm_size": Path(str(db) + "-shm").stat().st_size
        if Path(str(db) + "-shm").exists()
        else 0,
    }


def parse_function_ranges(text: str) -> list[tuple[int, int, str]]:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []

    ranges = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            ranges.append(
                (
                    node.lineno,
                    getattr(node, "end_lineno", node.lineno),
                    node.name,
                )
            )
    return ranges


def scan_source_files(root: Path) -> list[FileInfo]:
    result = []

    for path in root.rglob("*"):
        if not path.is_file():
            continue

        rel = path.relative_to(root)
        if any(part in EXCLUDED_PARTS for part in rel.parts):
            continue

        if path.suffix.lower() not in SOURCE_EXTENSIONS:
            continue

        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue

        result.append(
            FileInfo(
                path=path,
                rel=rel,
                text=text,
                function_ranges=(
                    parse_function_ranges(text)
                    if path.suffix.lower() == ".py"
                    else []
                ),
            )
        )

    return result


def enclosing_function(fi: FileInfo, line_no: int) -> str:
    candidates = [
        (end - start, name)
        for start, end, name in fi.function_ranges
        if start <= line_no <= end
    ]

    if not candidates:
        return ""

    candidates.sort()
    return candidates[0][1]


def classify(fi: FileInfo, function: str) -> set[str]:
    s = str(fi.rel).lower()
    f = function.lower()
    txt = fi.text.lower()
    result = set()

    if (
        "repository" in s
        or "repository" in f
        or f.startswith(("get_", "list_", "find_", "save_", "record_", "upsert_"))
    ):
        result.add("REPOSITORY")

    if (
        "@app.route" in txt
        or "@bp.route" in txt
        or "@blueprint.route" in txt
        or "_api.py" in s
        or "/api/" in s
        or "/routes/" in s
    ):
        result.add("API")

    if (
        "/templates/" in s
        or s.endswith(".html")
        or "/web/" in s
        or "web_" in s
    ):
        result.add("UI")

    if (
        s.endswith(".service")
        or s.endswith(".timer")
        or s.endswith(".cron")
        or "cron" in s
        or "scheduler" in s
        or "schedule" in f
        or "periodic" in f
    ):
        result.add("CRON_SCHEDULER")

    if "processor" in s or "processor" in f:
        result.add("PROCESSOR")

    if "/scripts/maintenance/" in s or "/maintenance/" in s:
        result.add("MAINTENANCE")

    if (
        "analytics" in s
        or "performance_collection" in s
        or "metric" in f
        or "performance" in f
        or "analytics" in f
    ):
        result.add("ANALYTICS")

    if "export" in s or "export" in f:
        result.add("EXPORT")

    if "/tests/" in s or fi.rel.name.startswith("test_"):
        result.add("TEST")

    return result


def normalize_identifier(raw: str) -> str:
    return raw.strip().strip('`"[]')


def collect_code_map(root: Path, tables: list[str]) -> dict:
    files = scan_source_files(root)
    table_set = {t.lower(): t for t in tables}

    refs = defaultdict(list)
    operations = defaultdict(lambda: defaultdict(list))
    categories = defaultdict(lambda: defaultdict(set))

    table_union = "|".join(
        sorted((re.escape(t) for t in tables), key=len, reverse=True)
    )
    raw_table_re = re.compile(
        rf'(?<![A-Za-z0-9_])(?P<table>{table_union})(?![A-Za-z0-9_])',
        re.IGNORECASE,
    )

    op_patterns = {
        "INSERT": re.compile(
            r'\bINSERT\s+(?:OR\s+\w+\s+)?INTO\s+[`"\[]?([A-Za-z_][A-Za-z0-9_]*)',
            re.IGNORECASE,
        ),
        "UPDATE": re.compile(
            r'\bUPDATE\s+[`"\[]?([A-Za-z_][A-Za-z0-9_]*)',
            re.IGNORECASE,
        ),
        "DELETE": re.compile(
            r'\bDELETE\s+FROM\s+[`"\[]?([A-Za-z_][A-Za-z0-9_]*)',
            re.IGNORECASE,
        ),
        "JOIN": re.compile(
            r'\bJOIN\s+[`"\[]?([A-Za-z_][A-Za-z0-9_]*)',
            re.IGNORECASE,
        ),
        "SELECT": re.compile(
            r'\bFROM\s+[`"\[]?([A-Za-z_][A-Za-z0-9_]*)',
            re.IGNORECASE,
        ),
    }

    for fi in files:
        line_starts = [0]
        for m in re.finditer("\n", fi.text):
            line_starts.append(m.end())

        def line_number(pos: int) -> int:
            import bisect
            return bisect.bisect_right(line_starts, pos)

        seen_refs = set()

        for m in raw_table_re.finditer(fi.text):
            table = table_set[m.group("table").lower()]
            ln = line_number(m.start())
            fn = enclosing_function(fi, ln)
            key = (str(fi.rel), ln, fn)

            if key not in seen_refs:
                refs[table].append(key)
                seen_refs.add(key)

            for cat in classify(fi, fn):
                categories[table][cat].add((str(fi.rel), fn))

        for op, pattern in op_patterns.items():
            seen = set()

            for m in pattern.finditer(fi.text):
                raw = normalize_identifier(m.group(1))
                table = table_set.get(raw.lower())
                if not table:
                    continue

                ln = line_number(m.start())
                fn = enclosing_function(fi, ln)
                key = (str(fi.rel), ln, fn)

                if key in seen:
                    continue

                seen.add(key)
                operations[table][op].append(key)

                for cat in classify(fi, fn):
                    categories[table][cat].add((str(fi.rel), fn))

    return {
        "files_count": len(files),
        "refs": refs,
        "operations": operations,
        "categories": categories,
    }


def markdown_table(headers, rows):
    out = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join(["---"] * len(headers)) + " |",
    ]

    for row in rows:
        out.append("| " + " | ".join(str(x) for x in row) + " |")

    return "\n".join(out)


def render_storage_map(db: Path, inv: dict) -> str:
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    rows = inv["rows"]
    heavy = inv["heavy_columns"]
    pragmas = inv["pragmas"]

    top_rows = [
        [
            f'`{r["table"]}`',
            r["rows"],
            f'{human_mb(r["table_bytes"]):.2f}',
            f'{human_mb(r["index_bytes"]):.2f}',
            f'{human_mb(r["total_bytes"]):.2f}',
            f'{r["avg_row_bytes"]:.1f}',
        ]
        for r in rows
        if r["total_bytes"] >= 1024 * 1024
    ]

    heavy_rows = [
        [
            f'`{r["table"]}`',
            f'`{r["column"]}`',
            r["type"] or "",
            f'{human_mb(r["total_bytes"]):.2f}',
            f'{r["avg_bytes"]:.1f}',
            r["max_bytes"],
        ]
        for r in heavy[:100]
    ]

    age_rows = [
        [
            f'`{r["table"]}`',
            f'`{r["column"]}`',
            r["rows"],
            r["oldest"],
            r["newest"],
        ]
        for r in sorted(inv["ages"], key=lambda x: (x["table"], x["column"]))
    ]

    fk_out = []

    for table in sorted(inv["outgoing"]):
        for fk in inv["outgoing"][table]:
            fk_out.append(
                [
                    f'`{table}.{fk["child_col"]}`',
                    f'`{fk["parent"]}.{fk["parent_col"]}`',
                    fk["on_update"],
                    fk["on_delete"],
                ]
            )

    return "\n".join(
        [
            "# DB_STORAGE_MAP",
            "",
            f"Generated: **{generated}**",
            "",
            f"Database: `{db}`",
            "",
            "## SQLite state",
            "",
            markdown_table(
                ["Metric", "Value"],
                [
                    ["database size MB", f'{human_mb(inv["db_size"]):.2f}'],
                    ["WAL size MB", f'{human_mb(inv["wal_size"]):.2f}'],
                    ["SHM size MB", f'{human_mb(inv["shm_size"]):.4f}'],
                    ["page_size", pragmas["page_size"]],
                    ["page_count", pragmas["page_count"]],
                    ["freelist_count", pragmas["freelist_count"]],
                    ["auto_vacuum", pragmas["auto_vacuum"]],
                    ["journal_mode", pragmas["journal_mode"]],
                    ["foreign_key_check rows", len(inv["fk_check"])],
                ],
            ),
            "",
            "## Tables >= 1 MB",
            "",
            markdown_table(
                ["Table", "Rows", "Table MB", "Index MB", "Total MB", "Avg row B"],
                top_rows,
            ),
            "",
            "## Largest TEXT / JSON / BLOB columns",
            "",
            markdown_table(
                ["Table", "Column", "Type", "Total MB", "Avg B", "Max B"],
                heavy_rows,
            ),
            "",
            "## Temporal coverage",
            "",
            markdown_table(
                ["Table", "Column", "Rows", "Oldest", "Newest"],
                age_rows,
            ),
            "",
            "## Foreign keys",
            "",
            markdown_table(
                ["Child", "Parent", "ON UPDATE", "ON DELETE"],
                fk_out,
            ),
            "",
            "## Notes",
            "",
            "- Generated automatically.",
            "- The database is opened in SQLite read-only mode.",
            "- Physical size does not determine whether data can be deleted.",
            "- Check `DB_DEPENDENCY_MAP.md` before retention or purge changes.",
            "",
        ]
    )


def render_dependency_map(tables: list[str], code: dict) -> str:
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    summary = []

    for table in tables:
        ops = code["operations"][table]
        refs = len(code["refs"][table])
        cats = ", ".join(sorted(code["categories"][table])) or "-"

        if refs or any(ops.values()):
            summary.append(
                [
                    f"`{table}`",
                    refs,
                    len(ops["SELECT"]),
                    len(ops["JOIN"]),
                    len(ops["INSERT"]),
                    len(ops["UPDATE"]),
                    len(ops["DELETE"]),
                    cats,
                ]
            )

    lines = [
        "# DB_DEPENDENCY_MAP",
        "",
        f"Generated: **{generated}**",
        "",
        f"Source files scanned: **{code['files_count']}**",
        "",
        "## Summary",
        "",
        markdown_table(
            [
                "Table", "Refs", "SELECT/FROM", "JOIN",
                "INSERT", "UPDATE", "DELETE", "Categories",
            ],
            summary,
        ),
        "",
        "## Detailed operations",
        "",
    ]

    for table in tables:
        ops = code["operations"][table]

        if not any(ops.values()):
            continue

        lines.extend([f"### `{table}`", ""])

        for op in ("SELECT", "JOIN", "INSERT", "UPDATE", "DELETE"):
            hits = sorted(set(ops[op]))
            if not hits:
                continue

            lines.extend([f"#### {op}", ""])

            for rel, line, fn in hits:
                suffix = f" — `{fn}()`" if fn else ""
                lines.append(f"- `{rel}:{line}`{suffix}")

            lines.append("")

    lines.extend(["## Classification by usage", ""])

    for cat in (
        "REPOSITORY",
        "API",
        "UI",
        "CRON_SCHEDULER",
        "PROCESSOR",
        "MAINTENANCE",
        "ANALYTICS",
        "EXPORT",
        "TEST",
    ):
        lines.extend([f"### {cat}", ""])
        found = False

        for table in tables:
            hits = sorted(code["categories"][table].get(cat, set()))
            if not hits:
                continue

            found = True
            lines.append(f"- `{table}`")

            for rel, fn in hits:
                suffix = f" — `{fn}()`" if fn else ""
                lines.append(f"  - `{rel}`{suffix}")

        if not found:
            lines.append("- None detected")

        lines.append("")

    no_refs = [t for t in tables if not code["refs"][t]]

    lines.extend(
        [
            "## Tables without detected code references",
            "",
            *[f"- `{table}`" for table in no_refs],
            "",
            "## Notes",
            "",
            "- Static analysis is not proof that a table is unused.",
            "- Dynamic SQL, generated identifiers, external tools and ad-hoc SQL may not be detected.",
            "- Do not delete a table solely because it has no detected reference.",
            "",
        ]
    )

    return "\n".join(lines)


def content_hash(text: str) -> str:
    normalized = re.sub(
        r"Generated: \*\*.*?\*\*",
        "Generated: **<ignored>**",
        text,
        count=1,
    )
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def check_or_write(path: Path, content: str, check: bool) -> bool:
    if check:
        if not path.exists():
            print(f"OUTDATED: {path} does not exist")
            return False

        existing = path.read_text(encoding="utf-8")

        if content_hash(existing) != content_hash(content):
            print(f"OUTDATED: {path}")
            return False

        print(f"OK: {path}")
        return True

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    print(f"WROTE: {path}")
    return True


def parse_args():
    parser = argparse.ArgumentParser(
        description="Generate Seller Workspace SQLite storage and dependency maps."
    )
    parser.add_argument("--database", type=Path, default=DEFAULT_DB)
    parser.add_argument("--storage-map", type=Path, default=DEFAULT_STORAGE_MAP)
    parser.add_argument("--dependency-map", type=Path, default=DEFAULT_DEP_MAP)
    parser.add_argument("--db-only", action="store_true")
    parser.add_argument("--code-only", action="store_true")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Do not write; exit non-zero if generated maps differ.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()

    if args.db_only and args.code_only:
        print(
            "ERROR: --db-only and --code-only are mutually exclusive",
            file=sys.stderr,
        )
        return 2

    db = args.database.resolve()

    if not db.exists():
        print(f"ERROR: database not found: {db}", file=sys.stderr)
        return 2

    with connect_readonly(db) as conn:
        tables = table_names(conn)

    ok = True

    if not args.code_only:
        inv = collect_db_inventory(db)
        content = render_storage_map(db, inv)
        ok = check_or_write(
            args.storage_map,
            content,
            args.check,
        ) and ok

    if not args.db_only:
        code = collect_code_map(ROOT, tables)
        content = render_dependency_map(tables, code)
        ok = check_or_write(
            args.dependency_map,
            content,
            args.check,
        ) and ok

    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
