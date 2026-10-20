import json
import os
import time
from typing import Dict, Optional, Tuple

from projects.seller_workspace.core.paths import ALIEXPRESS_TOKENS_PATH

GATEWAY = "https://api-sg.aliexpress.com/"
APPKEY = "512148"
APPSECRET = "FigZDect15rmWVtDH2SuOYkk98kd8skR"

AE_AUTH_ERROR_MARKERS = (
    "illegalaccesstoken",
    "invalidaccesstoken",
    "access token",
    "access_token",
    "unauthorized",
    "token expired",
    "expired token",
)

TOKENS_PATH = ALIEXPRESS_TOKENS_PATH
AUTH_REDIRECT_URI = os.getenv("ALIEXPRESS_AUTH_REDIRECT_URI", "https://google.com/")


def read_initial_tokens(tokens_path=TOKENS_PATH) -> Dict:
    if tokens_path.exists():
        return json.loads(tokens_path.read_text(encoding="utf-8"))
    return {}


def get_authorization_url(appkey=APPKEY, redirect_uri=AUTH_REDIRECT_URI) -> str:
    return (
        "https://api-sg.aliexpress.com/oauth/authorize"
        f"?response_type=code&force_auth=true&redirect_uri={redirect_uri}"
        f"&client_id={appkey}"
    )


def token_payload_from_response(
    response_body: Dict,
    fallback_refresh_token: Optional[str] = None,
) -> Dict:
    refresh_token = response_body.get("refresh_token") or fallback_refresh_token
    if not response_body.get("access_token") or not refresh_token:
        raise ValueError("Tokens not found in the response.")

    return {
        "access_token": response_body["access_token"],
        "refresh_token": refresh_token,
        "expire": response_body.get("expire_time") or response_body.get("expires_in"),
        "expire_time": response_body.get("expire_time"),
        "expires_in": response_body.get("expires_in"),
        "refresh_token_valid_time": response_body.get("refresh_token_valid_time"),
        "refresh_expires_in": response_body.get("refresh_expires_in"),
        "account": response_body.get("account"),
        "user_id": response_body.get("user_id"),
        "seller_id": response_body.get("seller_id"),
        "updated_at": int(time.time()),
    }


def save_tokens(token_payload: Dict, tokens_path=TOKENS_PATH) -> None:
    tmp_path = tokens_path.with_suffix(".tmp")
    tmp_path.write_text(
        json.dumps(token_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    tmp_path.replace(tokens_path)
    if os.geteuid() == 0:
        directory = tokens_path.parent.stat()
        os.chown(tokens_path, directory.st_uid, directory.st_gid)
        os.chmod(tokens_path, 0o664)


def load_tokens(tokens_path=TOKENS_PATH) -> Tuple[Optional[str], Optional[str]]:
    if not tokens_path.exists():
        raise FileNotFoundError(f"{tokens_path} not found.")

    current_tokens = json.loads(tokens_path.read_text(encoding="utf-8"))
    return current_tokens.get("access_token"), current_tokens.get("refresh_token")


def is_auth_error_response(response_body: Optional[Dict]) -> bool:
    if not isinstance(response_body, dict):
        return False

    error = response_body.get("error_response")
    if isinstance(error, dict):
        code = error.get("code", "")
        msg = error.get("msg", "")
    else:
        code = response_body.get("code", "")
        msg = response_body.get("msg", "")

    details = f"{code} {msg}".lower()
    return any(marker in details for marker in AE_AUTH_ERROR_MARKERS)
