import datetime
import os
import zipfile

from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

from projects.seller_workspace.core.logging import LogLevel, console


def upload_file_to_drive(creds, file_path, backup_folder_id=None):
    service = build("drive", "v3", credentials=creds)
    file_metadata = {"name": os.path.basename(file_path)}
    if backup_folder_id:
        file_metadata["parents"] = [backup_folder_id]

    media = MediaFileUpload(file_path)
    file = (
        service.files()
        .create(
            body=file_metadata,
            media_body=media,
            fields="id",
        )
        .execute()
    )

    console(LogLevel.INFO, f"Fichier mis en ligne : {file.get('id')}")


def create_zip(files):
    now = datetime.datetime.now()
    backup_dir = "backups"
    os.makedirs(backup_dir, exist_ok=True)
    _share_with_parent_owner(backup_dir, 0o775)
    zip_name = os.path.join(backup_dir, f"backup_{now.strftime('%Y-%m-%d_%H-%M-%S')}.zip")

    try:
        with zipfile.ZipFile(zip_name, "w", zipfile.ZIP_DEFLATED) as zipf:
            for file in files:
                if os.path.isfile(file):
                    arcname = os.path.relpath(file, start=os.getcwd())
                    zipf.write(file, arcname=arcname)
        console(LogLevel.INFO, f"Archive ZIP créée : {zip_name}")
        return zip_name
    except Exception as e:
        console(LogLevel.ERROR, f"Une erreur est survenue lors de la création de l'archive ZIP : {e}")
        return None


def delete_file(file):
    console(LogLevel.INFO, f"Suppression du fichier {file}")
    if os.path.exists(file):
        os.remove(file)
        console(LogLevel.INFO, f"{file} deleted")


def _share_with_parent_owner(path, mode):
    """A root cron must not leave a shared directory closed to the web user."""

    if os.geteuid() != 0:
        return
    parent = os.stat(os.path.dirname(os.path.abspath(path)))
    os.chown(path, parent.st_uid, parent.st_gid)
    os.chmod(path, mode)
