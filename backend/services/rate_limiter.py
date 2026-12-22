import time
from collections import deque
from functools import wraps
from threading import Lock

from flask import g, jsonify, request


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter (swap to Redis later)."""

    def __init__(self, max_buckets=5000):
        self._lock = Lock()
        self._buckets = {}
        self._max_buckets = max_buckets

    def allow(self, key: str, limit: int, window_seconds: int):
        now = time.monotonic()
        cutoff = now - window_seconds

        with self._lock:
            if len(self._buckets) > self._max_buckets:
                # Evict oldest idle buckets to keep memory bounded
                stale_keys = [k for k, dq in self._buckets.items() if not dq or dq[-1] < cutoff]
                for k in stale_keys:
                    self._buckets.pop(k, None)

            dq = self._buckets.get(key)
            if dq is None:
                dq = deque()
                self._buckets[key] = dq

            while dq and dq[0] <= cutoff:
                dq.popleft()

            if len(dq) >= limit:
                retry_after = max(1, int(window_seconds - (now - dq[0])))
                return False, retry_after

            dq.append(now)
            return True, 0

    def reset(self):
        with self._lock:
            self._buckets.clear()


limiter = SlidingWindowRateLimiter()


def rate_limit(limit: int, window_seconds: int, scope: str = "default"):
    """Decorator enforcing per-user/IP rate limits with 429 + Retry-After."""
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            user = getattr(g, "current_user", None)
            identity = user["email"] if user else (request.remote_addr or "unknown")
            key = f"{scope}:{identity}"
            allowed, retry_after = limiter.allow(key, limit, window_seconds)
            if not allowed:
                resp = jsonify({
                    "error": {
                        "code": "RATE_LIMITED",
                        "message": f"Rate limit exceeded. Try again in {retry_after}s.",
                        "request_id": getattr(g, "request_id", None),
                    }
                })
                resp.status_code = 429
                resp.headers["Retry-After"] = str(retry_after)
                return resp
            return fn(*args, **kwargs)
        return wrapper
    return decorator
