"""Stops what comes too often."""

import time
from collections import deque


class Pace:
    """At most `most` times in any `seconds`, for each key by itself. It forgets when Podium ends."""

    def __init__(self, most: int, seconds: float):
        self._most = most
        self._seconds = seconds
        self._times: dict[str, deque[float]] = {}

    def allows(self, key: str = "") -> bool:
        """Whether there is room for one more now. If there is, this one counts."""
        begin = time.monotonic() - self._seconds
        self._times = {one: times for one, times in self._times.items() if times[-1] > begin}
        times = self._times.setdefault(key, deque(maxlen=self._most))
        if len(times) == self._most and times[0] > begin:
            return False
        times.append(time.monotonic())
        return True
