import atexit
import os
import signal
import threading
import time

import psutil

import projects.seller_workspace.core.lock_watch as LLW
from projects.seller_workspace.core.logging import LogLevel, console

NON_RESPONSIVE_TIME_LIMIT = 120 * 60
CPU_THRESHOLD = 93.0

_cleanup_lock_level = None
_cleanup_lock_additional_number = None
_cleanup_registered = False


def monitor_system_and_terminate(lock_level, lock_additional_number=None):
    console(LogLevel.INFO, "Démarrage de la surveillance du système...")
    non_responsive_start_time = None

    while True:
        cpu_usage = psutil.cpu_percent(interval=1)

        if cpu_usage > CPU_THRESHOLD:
            if non_responsive_start_time is None:
                non_responsive_start_time = time.time()
                console(LogLevel.WARN, "Surcharge détectée, démarrage du chronomètre...")
            else:
                elapsed_time = time.time() - non_responsive_start_time
                console(LogLevel.WARN, f"Temps écoulé depuis la surcharge : {elapsed_time} secondes")
                if elapsed_time >= NON_RESPONSIVE_TIME_LIMIT:
                    timeout_minutes = NON_RESPONSIVE_TIME_LIMIT // 60
                    console(
                        LogLevel.WARN,
                        f"La surcharge a duré plus de {timeout_minutes} minutes. Arrêt du processus en cours...",
                    )
                    LLW.remove_lock(lock_level, lock_additional_number)
                    os.kill(os.getpid(), signal.SIGTERM)
                    break
        else:
            if non_responsive_start_time is not None:
                elapsed_time = time.time() - non_responsive_start_time
                console(
                    LogLevel.INFO,
                    f"Surcharge terminée après {round(elapsed_time, 2)} secondes. Chronomètre réinitialisé.",
                )
            non_responsive_start_time = None

        time.sleep(5)


def start_monitoring_thread(lock_level, lock_additional_number=None):
    register_lock_cleanup(lock_level, lock_additional_number)
    monitor_thread = threading.Thread(
        target=monitor_system_and_terminate,
        args=(lock_level, lock_additional_number),
        daemon=True,
    )
    monitor_thread.start()
    return monitor_thread


def _remove_registered_lock():
    if _cleanup_lock_level is None:
        return
    LLW.remove_lock(_cleanup_lock_level, _cleanup_lock_additional_number)


def _termination_handler(signum, frame):
    console(LogLevel.WARN, f"Signal {signum} reçu, suppression du lock avant arrêt.")
    _remove_registered_lock()
    raise SystemExit(1)


def register_lock_cleanup(lock_level, lock_additional_number=None):
    global _cleanup_lock_level, _cleanup_lock_additional_number, _cleanup_registered

    _cleanup_lock_level = lock_level
    _cleanup_lock_additional_number = lock_additional_number

    if _cleanup_registered:
        return

    atexit.register(_remove_registered_lock)
    signal.signal(signal.SIGTERM, _termination_handler)
    signal.signal(signal.SIGINT, _termination_handler)
    _cleanup_registered = True
