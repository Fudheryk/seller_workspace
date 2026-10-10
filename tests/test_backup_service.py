from unittest.mock import Mock

import projects.seller_workspace.services.backup as BS


def test_upload_file_to_drive_builds_metadata(monkeypatch):
    monkeypatch.setattr(BS, "console", lambda *args, **kwargs: None)
    created = {}

    files_resource = Mock()
    files_resource.create.return_value.execute.return_value = {"id": "file-id"}
    service = Mock()
    service.files.return_value = files_resource
    monkeypatch.setattr(BS, "build", Mock(return_value=service))
    monkeypatch.setattr(BS, "MediaFileUpload", Mock(return_value="media"))

    def capture_create(**kwargs):
        created.update(kwargs)
        return Mock(execute=Mock(return_value={"id": "file-id"}))

    files_resource.create.side_effect = capture_create

    BS.upload_file_to_drive("creds", "backup.zip", "folder-id")

    BS.build.assert_called_once_with("drive", "v3", credentials="creds")
    BS.MediaFileUpload.assert_called_once_with("backup.zip")
    assert created == {
        "body": {"name": "backup.zip", "parents": ["folder-id"]},
        "media_body": "media",
        "fields": "id",
    }
