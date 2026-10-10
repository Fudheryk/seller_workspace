import os
import shutil
import subprocess
from pathlib import Path

from projects.seller_workspace.core.logging import LogLevel, console
from projects.seller_workspace.services.backup import create_zip, delete_file, upload_file_to_drive
from projects.seller_workspace.services.credentials import get_shop_credentials

BACKUP_FOLDER_ID = "1Tal5g3-PFGFGhsA3W1tI2vtixdioF5Sb"
CRONTAB_BACKUP_FILE = "projects/seller_workspace/ops/root_crontab.txt"
SYSTEMD_SERVICE_FILE = "/etc/systemd/system/project-flask.service"
SYSTEMD_SERVICE_SNAPSHOT_FILE = "projects/infra/gateway/project-flask.service.runtime"
BACKUP_KEEP_COUNT = 14

ROOT_BACKUP_EXTENSIONS = (".py", ".sh")
ROOT_BACKUP_FILES = [
    "projects/infra/.env",
    "projects/infra/.gitignore",
    "projects/infra/dev/.flake8",
    "projects/infra/dev/.coveragerc",
    "projects/infra/dev/pyproject.toml",
    "projects/seller_workspace/pytest.ini",
    "projects/thai_english/pytest.ini",
    "projects/breakout_ai_public/pytest.ini",
    "projects/infra/gateway/pytest.ini",
    "projects/infra/dev/requirements-dev.txt",
    "projects/infra/dev/requirements.txt",
    "projects/seller_workspace/data/aliexpress_tokens.json",
    "projects/seller_workspace/data/database.db",
    CRONTAB_BACKUP_FILE,
]
BACKUP_DIRECTORIES = [
    "projects",
]
EXCLUDED_DIRECTORIES = {
    ".pytest_cache",
    ".git",
    ".venv",
    "__pycache__",
    "backups",
    "cache",
    "locks",
    "logs",
}
EXCLUDED_FILES = {
    "refresh_token.log",
    "logs/refresh_token.log",
    "projects/seller_workspace/runtime/logs/refresh_token.log",
    ".coverage",
}


def should_backup_path(path):
    path = Path(path)
    parts = set(path.parts)
    if parts & EXCLUDED_DIRECTORIES:
        return False
    if path.name in EXCLUDED_FILES or str(path) in EXCLUDED_FILES:
        return False
    return path.is_file()


def add_file(files, path):
    if should_backup_path(path):
        files.add(str(path))


def filesToSave():
    files = set()

    for path in Path(".").iterdir():
        if path.is_file() and path.suffix in ROOT_BACKUP_EXTENSIONS:
            add_file(files, path)

    for path in ROOT_BACKUP_FILES:
        add_file(files, Path(path))

    if os.path.exists(SYSTEMD_SERVICE_FILE):
        snapshot_path = Path(SYSTEMD_SERVICE_SNAPSHOT_FILE)
        snapshot_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(SYSTEMD_SERVICE_FILE, snapshot_path)
        add_file(files, snapshot_path)

    for folder in BACKUP_DIRECTORIES:
        root_path = Path(folder)
        if not root_path.is_dir():
            continue
        for path in root_path.rglob("*"):
            if folder == "projects" and "data" in path.relative_to(root_path).parts:
                continue
            add_file(files, path)

    return sorted(files)


def cleanup_old_backups(service):
    try:
        all_files = []
        page_token = None
        while True:
            result = (
                service.files()
                .list(
                    q=f"'{BACKUP_FOLDER_ID}' in parents",
                    pageSize=100,
                    orderBy="createdTime desc",
                    fields="nextPageToken, files(id, name)",
                    pageToken=page_token,
                )
                .execute()
            )
            all_files.extend(result.get("files", []))
            page_token = result.get("nextPageToken")
            if not page_token:
                break

        to_delete = all_files[BACKUP_KEEP_COUNT:]
        for file in to_delete:
            service.files().delete(fileId=file["id"]).execute()
        if to_delete:
            console(LogLevel.INFO, f"{len(to_delete)} anciens backups supprimés de GDrive")
    except Exception as e:
        console(LogLevel.ERROR, f"Erreur nettoyage backups GDrive : {e}")


def backup_crontab():
    try:
        crontab_path = Path(CRONTAB_BACKUP_FILE)
        crontab_path.parent.mkdir(parents=True, exist_ok=True)
        with crontab_path.open("w") as f:
            subprocess.run(["crontab", "-l"], stdout=f, check=True)
    except Exception as e:
        console(LogLevel.ERROR, f"Erreur lors de la sauvegarde de crontab : {e}")


def main():
    try:
        backup_crontab()
        files = filesToSave()
        zip_file = create_zip(files)
        if zip_file:
            from googleapiclient.discovery import build

            creds = get_shop_credentials(1)
            service = build("drive", "v3", credentials=creds)
            cleanup_old_backups(service)
            upload_file_to_drive(creds, zip_file, BACKUP_FOLDER_ID)
            delete_file(zip_file)
        return 0
    except Exception as e:
        console(LogLevel.ERROR, f"Une erreur est survenue : {e}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
