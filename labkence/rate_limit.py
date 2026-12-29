"""Limits how often the API can be used, to protect the Earth Engine quota."""

import collections
import threading

_HOUR_S = 3600
_DAY_S = 24 * _HOUR_S


class RateLimiter:
    """Allows some requests per visitor and hour, and per day in total.

    shortcut: counts live in memory, so they restart with the server and are
    not shared. Move them to a database when running several instances.
    """

    def __init__(self, per_visitor_hour: int = 30, per_day: int = 500):
        self._per_visitor_hour = per_visitor_hour
        self._per_day = per_day
        self._requests = collections.deque()  # (time, visitor), oldest first.
        self._lock = threading.Lock()

    def allow(self, visitor: str, now: float) -> bool:
        """Counts a request, unless the visitor or the day is at the limit.

        Args:
            visitor: Who makes the request, such as an IP address.
            now: Current time in seconds, from a clock that never goes back.
        """
        with self._lock:
            while self._requests and self._requests[0][0] <= now - _DAY_S:
                self._requests.popleft()
            recent = sum(
                who == visitor and when > now - _HOUR_S
                for when, who in self._requests
            )
            if (
                recent >= self._per_visitor_hour
                or len(self._requests) >= self._per_day
            ):
                return False
            self._requests.append((now, visitor))
            return True
