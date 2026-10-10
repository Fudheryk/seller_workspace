import os
import random
import threading
import time

AMAZON_MIN_REQUEST_GAP_S = float(os.getenv("AMAZON_MIN_REQUEST_GAP_S", "2.5"))
AMAZON_CAPTCHA_BASE_BACKOFF_S = float(os.getenv("AMAZON_CAPTCHA_BASE_BACKOFF_S", "8"))
AMAZON_CAPTCHA_MAX_BACKOFF_S = float(os.getenv("AMAZON_CAPTCHA_MAX_BACKOFF_S", "120"))

_REQUEST_GAP_LOCK = threading.Lock()
_LAST_REQUEST_TS = 0.0


def enforce_request_gap():
    global _LAST_REQUEST_TS
    if AMAZON_MIN_REQUEST_GAP_S <= 0:
        return
    with _REQUEST_GAP_LOCK:
        now = time.time()
        elapsed = now - _LAST_REQUEST_TS
        wait_s = AMAZON_MIN_REQUEST_GAP_S - elapsed
        if wait_s > 0:
            time.sleep(wait_s + random.uniform(0.15, 0.6))
        _LAST_REQUEST_TS = time.time()


def captcha_backoff(attempt_index: int) -> float:
    base = AMAZON_CAPTCHA_BASE_BACKOFF_S * (2 ** max(0, attempt_index))
    cap = min(base, AMAZON_CAPTCHA_MAX_BACKOFF_S)
    return random.uniform(cap * 0.65, cap)
