#!/usr/bin/env python3
import argparse
from pathlib import Path


def provider_files(providers_dir: Path):
    return sorted(
        path for path in providers_dir.rglob("*.py") if "__pycache__" not in path.parts and path.name != "__init__.py"
    )


def line_count(path: Path) -> int:
    with path.open(encoding="utf-8") as handle:
        return sum(1 for _line in handle)


def main() -> int:
    parser = argparse.ArgumentParser(description="Check provider module sizes.")
    parser.add_argument("--providers-dir", default="providers")
    parser.add_argument("--max-lines", type=int, default=300)
    args = parser.parse_args()

    providers_dir = Path(args.providers_dir)
    oversized = []
    for path in provider_files(providers_dir):
        count = line_count(path)
        if count > args.max_lines:
            oversized.append((path, count))

    if not oversized:
        return 0

    print(f"Provider modules above {args.max_lines} lines:")
    for path, count in oversized:
        print(f"- {path}: {count} lines")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
