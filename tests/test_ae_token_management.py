import json

import projects.seller_workspace.scripts.maintenance.aliexpress_token_cli as create_ae_token
from projects.seller_workspace.providers import aliexpress as AE


def test_create_ae_token_extracts_code_from_redirect_url():
    url = "https://google.com/?code=SELLER_CODE_123&state=ignored"

    assert create_ae_token._extract_code(url) == "SELLER_CODE_123"


def test_token_payload_keeps_refresh_metadata():
    payload = AE._token_payload_from_response(
        {
            "access_token": "access",
            "refresh_token": "refresh",
            "expire_time": 1783202402000,
            "expires_in": 2592000,
            "refresh_token_valid_time": 1780653500000,
            "refresh_expires_in": 43098,
            "account": "seller@example.com",
            "user_id": "123",
            "seller_id": "456",
        }
    )

    assert payload["access_token"] == "access"
    assert payload["refresh_token"] == "refresh"
    assert payload["expire"] == 1783202402000
    assert payload["refresh_token_valid_time"] == 1780653500000
    assert payload["refresh_expires_in"] == 43098
    assert payload["account"] == "seller@example.com"
    assert isinstance(payload["updated_at"], int)


def test_save_and_load_tokens_atomically(tmp_path, monkeypatch):
    token_path = tmp_path / "aliexpress_tokens.json"
    monkeypatch.setattr(AE.service, "TOKENS_PATH", token_path)

    AE.save_tokens({"access_token": "access", "refresh_token": "refresh"})

    assert json.loads(token_path.read_text(encoding="utf-8")) == {
        "access_token": "access",
        "refresh_token": "refresh",
    }
    assert AE.load_tokens() == ("access", "refresh")


def test_root_token_save_returns_the_file_to_the_directory_owner(tmp_path, monkeypatch):
    from projects.seller_workspace.providers.aliexpress import tokens as token_store

    token_path = tmp_path / "aliexpress_tokens.json"
    monkeypatch.setattr(token_store.os, "geteuid", lambda: 0)
    calls = {}
    monkeypatch.setattr(token_store.os, "chown", lambda path, uid, gid: calls.setdefault("chown", (uid, gid)))
    monkeypatch.setattr(token_store.os, "chmod", lambda path, mode: calls.setdefault("chmod", mode))
    token_store.save_tokens({"access_token": "access", "refresh_token": "refresh"}, token_path)
    directory = tmp_path.stat()
    assert calls["chown"] == (directory.st_uid, directory.st_gid)
    assert calls["chmod"] == 0o664


def test_aliexpress_auth_error_response_is_detected():
    response = {
        "error_response": {
            "code": "IllegalAccessToken",
            "msg": "The access token is invalid or expired.",
        }
    }

    assert AE._is_auth_error_response(response) is True
