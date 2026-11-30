"""Global pytest isolation for seller-workspace runtime files."""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path


_TEST_RUNTIME_DIR = Path(
    tempfile.mkdtemp(prefix=f"seller-workspace-pytest-{os.getpid()}-")
)

# This root conftest is loaded before test modules. Every path derived by
# core.paths, including activity logs created by subprocesses, therefore stays
# outside the production runtime directory.
os.environ["SELLER_WORKSPACE_RUNTIME_DIR"] = str(_TEST_RUNTIME_DIR)

# A few pytest startup plugins import project helpers before root conftests are
# executed. Rebind an already imported paths/logging module as well; later
# imports then inherit the same isolated locations.
from projects.seller_workspace.core import logging as _runtime_logging  # noqa: E402
from projects.seller_workspace.core import paths as _runtime_paths  # noqa: E402

_runtime_paths.RUNTIME_DIR = _TEST_RUNTIME_DIR
_runtime_paths.LOGS_DIR = _TEST_RUNTIME_DIR / "logs"
_runtime_paths.CACHE_DIR = _TEST_RUNTIME_DIR / "cache"
_runtime_paths.LOCKS_DIR = _TEST_RUNTIME_DIR / "locks"
_runtime_paths.BACKUPS_DIR = _TEST_RUNTIME_DIR / "backups"
_runtime_paths.REFRESH_TOKEN_LOG_PATH = _runtime_paths.LOGS_DIR / "refresh_token.log"
_runtime_paths.AE_TOKEN_ACTION_REQUIRED_PATH = (
    _runtime_paths.LOGS_DIR / "ae_token_action_required.txt"
)
_runtime_paths.AE_TOKEN_EMAIL_SENT_PATH = (
    _runtime_paths.LOGS_DIR / "ae_token_action_required.email-sent.json"
)
_runtime_logging.LOGS_DIR = _runtime_paths.LOGS_DIR
_runtime_logging.DEBUG_LOG_FOLDER = str(_runtime_paths.LOGS_DIR) + "/"
_runtime_logging.ACTIVITY_LOG_FILE = str(
    _runtime_paths.LOGS_DIR / _runtime_logging.activity_log_path().name
)


def pytest_sessionfinish(session, exitstatus):  # noqa: ARG001
    shutil.rmtree(_TEST_RUNTIME_DIR, ignore_errors=True)
