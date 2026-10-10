import sqlite3
import time

from projects.seller_workspace.core.logging import LogLevel, console


def retry_operation(func, *args, retry_attempts=10, retry_delay=2, console_func=None, sleep_func=None, **kwargs):
    console_func = console_func or console
    sleep_func = sleep_func or time.sleep
    func_name = func.__name__
    result = None
    console_func(LogLevel.INFO, f"[{func_name}] Start")

    try:
        for attempt in range(retry_attempts):
            try:
                if attempt > 0:
                    console_func(LogLevel.WARN, f"[{func_name}] Attempt {attempt + 1} of {retry_attempts}")
                result = func(*args, **kwargs)
                break
            except sqlite3.OperationalError as e:
                if "database is locked" in str(e):
                    console_func(
                        LogLevel.WARN, f"[{func_name}] Database is locked, retrying in {retry_delay} seconds..."
                    )
                    sleep_func(retry_delay)
                else:
                    console_func(LogLevel.ERROR, f"[{func_name}] OperationalError: {e}")
                    break
            except Exception as e:
                console_func(LogLevel.ERROR, f"[{func_name}] Error: {e}")
                break
    finally:
        console_func(LogLevel.INFO, f"[{func_name}] End")

    if result is None:
        console_func(LogLevel.WARN, f"[{func_name}] Max retry attempts reached. Operation failed.")

    return result
