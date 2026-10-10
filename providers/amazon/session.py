import os
import threading
from pathlib import Path
from urllib.parse import quote

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from projects.seller_workspace.providers.amazon.marketplace import _marketplace_suffix


def _load_project_dotenv():
    """Load project settings before Amazon's module-level constants are resolved."""
    env_path = Path(__file__).resolve().parents[3] / "infra" / ".env"
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key:
            os.environ.setdefault(key, value.strip())


_load_project_dotenv()

try:
    from curl_cffi import requests as _curl_requests

    _CURL_CFFI_AVAILABLE = True
except ImportError:
    _CURL_CFFI_AVAILABLE = False


AMAZON_UK_PROXY_URL = os.getenv("AMAZON_UK_PROXY_URL", "").strip()
AMAZON_UK_PROXY_HOST = os.getenv("AMAZON_UK_PROXY_HOST", "").strip()
AMAZON_UK_PROXY_PORT = os.getenv("AMAZON_UK_PROXY_PORT", "").strip()
AMAZON_UK_PROXY_USERNAME = os.getenv("AMAZON_UK_PROXY_USERNAME", "").strip()
AMAZON_UK_PROXY_PASSWORD = os.getenv("AMAZON_UK_PROXY_PASSWORD", "").strip()
AMAZON_UK_PROXY_SCHEME = os.getenv("AMAZON_UK_PROXY_SCHEME", "http").strip() or "http"

_SESSION_LOCK = threading.Lock()
_HTTP_SESSION = None
_HTTP_SESSION_UK_PROXY = None


def create_http_session():
    if _CURL_CFFI_AVAILABLE:
        session = _curl_requests.Session(impersonate="chrome131")
        session.trust_env = False
        return session
    session = requests.Session()
    retry = Retry(
        total=2,
        connect=2,
        read=2,
        status=2,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset(["GET", "HEAD"]),
        backoff_factor=1.0,
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry, pool_connections=20, pool_maxsize=20)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.trust_env = False
    return session


def resolved_uk_proxy_url() -> str:
    if AMAZON_UK_PROXY_URL:
        return AMAZON_UK_PROXY_URL
    if not AMAZON_UK_PROXY_HOST:
        return ""
    auth = ""
    if AMAZON_UK_PROXY_USERNAME:
        user = quote(AMAZON_UK_PROXY_USERNAME, safe="")
        pwd = quote(AMAZON_UK_PROXY_PASSWORD, safe="")
        auth = f"{user}:{pwd}@"
    port = f":{AMAZON_UK_PROXY_PORT}" if AMAZON_UK_PROXY_PORT else ""
    return f"{AMAZON_UK_PROXY_SCHEME}://{auth}{AMAZON_UK_PROXY_HOST}{port}"


def create_http_session_uk_proxy() -> requests.Session:
    session = create_http_session()
    proxy_url = resolved_uk_proxy_url()
    if proxy_url:
        session.proxies = {"http": proxy_url, "https": proxy_url}
    return session


def get_http_session(url: str = "", reset: bool = False) -> requests.Session:
    global _HTTP_SESSION, _HTTP_SESSION_UK_PROXY
    use_uk_proxy = (_marketplace_suffix(url) == "co.uk") and bool(resolved_uk_proxy_url())
    with _SESSION_LOCK:
        if use_uk_proxy:
            if reset or _HTTP_SESSION_UK_PROXY is None:
                if _HTTP_SESSION_UK_PROXY is not None:
                    _HTTP_SESSION_UK_PROXY.close()
                _HTTP_SESSION_UK_PROXY = create_http_session_uk_proxy()
            return _HTTP_SESSION_UK_PROXY

        if reset or _HTTP_SESSION is None:
            if _HTTP_SESSION is not None:
                _HTTP_SESSION.close()
            _HTTP_SESSION = create_http_session()
        return _HTTP_SESSION
