import inspect
import os
import threading
import time
from enum import Enum

from projects.seller_workspace.core.paths import LOGS_DIR

DEBUG_LOG_FOLDER = str(LOGS_DIR) + "/"
ACTIVITY_LOG_FILE = str(LOGS_DIR / f"activity_{time.strftime('%Y%m%d')}.txt")
DEBUG_LOG_FILE = str(LOGS_DIR / f"debug_{time.strftime('%Y%m%d')}.txt")
_SHARED_LOG_MODE = 0o664


class LogLevel(Enum):
    DEBUG = "DEBUG"
    ERROR = "ERROR"
    INFO = "INFO"
    WARN = "WARN"


def activity_log_path():
    """Path of today's activity log. A long-running process must not keep yesterday's name."""

    return LOGS_DIR / f"activity_{time.strftime('%Y%m%d')}.txt"


def _share_activity_log(handle):
    """A root cron must not leave the daily log owned by root and closed to the web process."""

    if os.geteuid() != 0:
        return
    directory = LOGS_DIR.stat()
    os.fchown(handle.fileno(), directory.st_uid, directory.st_gid)
    os.fchmod(handle.fileno(), _SHARED_LOG_MODE)


def log_activity(message):
    path = activity_log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        _share_activity_log(handle)
        handle.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} - {message}\n")


def console(level, message, log=True):
    if not isinstance(level, LogLevel):
        raise ValueError(f"Invalid log level: {level}")
    caller_name = inspect.stack()[1].function
    message = f"[{level.value}] [{threading.current_thread().name}] [{caller_name}] {message}"
    print(message)
    if log:
        log_activity(message)
