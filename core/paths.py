import os
from pathlib import Path

SELLER_WORKSPACE_DIR = Path(__file__).resolve().parents[1]
PROJECTS_DIR = SELLER_WORKSPACE_DIR.parent
PROJECT_ROOT = PROJECTS_DIR.parent
ENV_PATH = PROJECTS_DIR / "infra" / ".env"
VENV_DIR = PROJECTS_DIR / "infra" / ".venv"
DATA_DIR = SELLER_WORKSPACE_DIR / "data"

DATABASE_PATH = DATA_DIR / "database.db"
ALIEXPRESS_TOKENS_PATH = DATA_DIR / "aliexpress_tokens.json"

RUNTIME_DIR = Path(
    os.environ.get("SELLER_WORKSPACE_RUNTIME_DIR", SELLER_WORKSPACE_DIR / "runtime")
).expanduser()
LOGS_DIR = RUNTIME_DIR / "logs"
CACHE_DIR = RUNTIME_DIR / "cache"
LOCKS_DIR = RUNTIME_DIR / "locks"
BACKUPS_DIR = RUNTIME_DIR / "backups"

REFRESH_TOKEN_LOG_PATH = LOGS_DIR / "refresh_token.log"
AE_TOKEN_ACTION_REQUIRED_PATH = LOGS_DIR / "ae_token_action_required.txt"
AE_TOKEN_EMAIL_SENT_PATH = LOGS_DIR / "ae_token_action_required.email-sent.json"

AOSOM_FEED_CACHE_PATH = CACHE_DIR / "aosom_feed.txt"
TBTRADE_FEED_CACHE_PATH = CACHE_DIR / "tbtrade_feed.csv"
