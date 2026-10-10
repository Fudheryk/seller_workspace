import inspect
import threading
import time
from enum import Enum

from projects.seller_workspace.core.paths import LOGS_DIR

DEBUG_LOG_FOLDER = str(LOGS_DIR) + "/"
ACTIVITY_LOG_FILE = str(LOGS_DIR / f"activity_{time.strftime('%Y%m%d')}.txt")
DEBUG_LOG_FILE = str(LOGS_DIR / f"debug_{time.strftime('%Y%m%d')}.txt")


class LogLevel(Enum):
    DEBUG = "DEBUG"
    ERROR = "ERROR"
    INFO = "INFO"
    WARN = "WARN"


def log_activity(message):
    with open(ACTIVITY_LOG_FILE, "a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} - {message}\n")


def console(level, message, log=True):
    if not isinstance(level, LogLevel):
        raise ValueError(f"Invalid log level: {level}")
    caller_name = inspect.stack()[1].function
    message = f"[{level.value}] [{threading.current_thread().name}] [{caller_name}] {message}"
    print(message)
    if log:
        log_activity(message)
