from __future__ import annotations

import gzip
import hashlib
import json
import os
import shutil
import threading
import time
import uuid
from pathlib import Path

from projects.seller_workspace.core.paths import DATA_DIR

ARCHIVE_DIR = Path(os.getenv("AMAZON_UNCONFIRMED_ARCHIVE_DIR", str(DATA_DIR / "amazon_unconfirmed")))
RETENTION_DAYS = int(os.getenv("AMAZON_UNCONFIRMED_RETENTION_DAYS", "14"))
MAX_BYTES = int(os.getenv("AMAZON_UNCONFIRMED_MAX_BYTES", str(250 * 1024 * 1024)))
TARGET_BYTES = int(os.getenv("AMAZON_UNCONFIRMED_TARGET_BYTES", str(225 * 1024 * 1024)))

_LOCK = threading.Lock()


def archive_amazon_unconfirmed(
    *,
    product_id: int,
    url: str,
    observations: list[dict],
    decision_reason: str,
    now: int | None = None,
    archive_dir: str | Path | None = None,
) -> Path:
    """Store both raw Amazon attempts as gzip HTML plus compact metadata."""

    captured_at = int(time.time()) if now is None else int(now)
    root = Path(archive_dir) if archive_dir is not None else ARCHIVE_DIR
    capture_id = f"{captured_at}-{int(product_id)}-{uuid.uuid4().hex[:8]}"
    capture_dir = root / time.strftime("%Y%m%d", time.localtime(captured_at)) / capture_id

    with _LOCK:
        capture_dir.mkdir(parents=True, exist_ok=False)
        try:
            attempt_metadata = []
            for attempt, observation in enumerate(observations, start=1):
                html = str(observation.get("_source_html") or "")
                filename = None
                digest = None
                if html:
                    raw = html.encode("utf-8", errors="replace")
                    filename = f"attempt-{attempt}.html.gz"
                    with gzip.open(capture_dir / filename, "wb", compresslevel=6) as output:
                        output.write(raw)
                    digest = hashlib.sha256(raw).hexdigest()
                public_observation = {
                    key: value for key, value in observation.items() if not key.startswith("_source_")
                }
                attempt_metadata.append(
                    public_observation
                    | {
                        "attempt": attempt,
                        "source_file": filename,
                        "source_sha256": digest,
                    }
                )

            metadata = {
                "capture_id": capture_id,
                "captured_at": captured_at,
                "product_id": int(product_id),
                "url": str(url),
                "result": "AMAZON_UNCONFIRMED",
                "decision_reason": decision_reason,
                "attempts": attempt_metadata,
            }
            (capture_dir / "metadata.json").write_text(
                json.dumps(metadata, ensure_ascii=False, indent=2, sort_keys=True),
                encoding="utf-8",
            )
            maintain_archive(now=captured_at, archive_dir=root, _already_locked=True)
        except Exception:
            shutil.rmtree(capture_dir, ignore_errors=True)
            raise
    return capture_dir


def list_captures(
    *,
    product_id: int | None = None,
    limit: int = 50,
    archive_dir: str | Path | None = None,
) -> list[dict]:
    root = Path(archive_dir) if archive_dir is not None else ARCHIVE_DIR
    captures = []
    for metadata_path in root.glob("*/*/metadata.json") if root.exists() else []:
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if product_id is not None and int(metadata.get("product_id", -1)) != int(product_id):
            continue
        metadata["capture_path"] = str(metadata_path.parent)
        captures.append(metadata)
    captures.sort(key=lambda item: (int(item.get("captured_at", 0)), item.get("capture_id", "")), reverse=True)
    return captures[: max(1, int(limit))]


def maintain_archive(
    *,
    now: int | None = None,
    archive_dir: str | Path | None = None,
    _already_locked: bool = False,
) -> dict:
    root = Path(archive_dir) if archive_dir is not None else ARCHIVE_DIR
    current_time = int(time.time()) if now is None else int(now)

    def maintain():
        capture_dirs = _capture_directories(root)
        cutoff = current_time - max(1, RETENTION_DAYS) * 86400
        removed = 0
        for capture_dir in capture_dirs:
            if _capture_timestamp(capture_dir) < cutoff:
                shutil.rmtree(capture_dir, ignore_errors=True)
                removed += 1

        capture_dirs = _capture_directories(root)
        total_bytes = sum(_directory_bytes(path) for path in capture_dirs)
        target = min(MAX_BYTES, TARGET_BYTES)
        if total_bytes > MAX_BYTES:
            for capture_dir in capture_dirs:
                size = _directory_bytes(capture_dir)
                shutil.rmtree(capture_dir, ignore_errors=True)
                total_bytes -= size
                removed += 1
                if total_bytes <= target:
                    break
        _remove_empty_directories(root)
        return {"captures": len(_capture_directories(root)), "bytes": max(0, total_bytes), "removed": removed}

    if _already_locked:
        return maintain()
    with _LOCK:
        return maintain()


def _capture_directories(root: Path) -> list[Path]:
    if not root.exists():
        return []
    paths = [path.parent for path in root.glob("*/*/metadata.json")]
    return sorted(paths, key=lambda path: (_capture_timestamp(path), path.name))


def _capture_timestamp(capture_dir: Path) -> int:
    try:
        return int(capture_dir.name.split("-", 1)[0])
    except (ValueError, IndexError):
        return int(capture_dir.stat().st_mtime)


def _directory_bytes(path: Path) -> int:
    return sum(file.stat().st_size for file in path.iterdir() if file.is_file())


def _remove_empty_directories(root: Path) -> None:
    if not root.exists():
        return
    for directory in sorted((path for path in root.glob("*") if path.is_dir()), reverse=True):
        try:
            directory.rmdir()
        except OSError:
            pass
