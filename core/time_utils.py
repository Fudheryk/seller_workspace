import math
import time


def timestamp_to_days(timestamp):
    current_timestamp = time.time()
    diff_timestamp = current_timestamp - timestamp
    return math.ceil(diff_timestamp / (60 * 60 * 24))
