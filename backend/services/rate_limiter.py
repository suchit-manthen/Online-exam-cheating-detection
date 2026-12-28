import logging
import time
import uuid
from collections import deque
from functools import wraps
from threading import Lock

from flask import g, jsonify, request

from config import Config

logger = logging.getLogger(__name__)


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter."""

    def __init__(self, max_buckets=5000):
        self._lock = Lock()
        self._buckets = {}
        self._max_buckets = max_buckets

    def allow(self, key: str, limit: int, window_seconds: int):
        now = time.monotonic()
        cutoff = now - window_seconds

        with self._lock:
            if len(self._buckets) >= self._max_buckets and key not in self._buckets:
                stale_keys = [k for k, dq in self._buckets.items() if not dq or dq[-1] < cutoff]
                for k in stale_keys:
                    self._buckets.pop(k, None)
                while len(self._buckets) >= self._max_buckets:
                    self._buckets.pop(next(iter(self._buckets)), None)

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


class RedisSlidingWindowRateLimiter:
    """Distributed sliding-window rate limiter using Redis sorted sets."""

    def __init__(self, redis_client, prefix: str = "rl"):
        self._r = redis_client
        self._prefix = prefix
        self._fallback = SlidingWindowRateLimiter()

    def allow(self, key: str, limit: int, window_seconds: int):
        now = time.time()
        cutoff = now - window_seconds
        rkey = f"{self._prefix}:{key}"
        member = f"{now:.6f}:{uuid.uuid4().hex[:6]}"
        try:
            pipe = self._r.pipeline()
            pipe.zremrangebyscore(rkey, "-inf", cutoff)
            pipe.zcard(rkey)
            pipe.zadd(rkey, {member: now})
            pipe.expire(rkey, int(window_seconds) + 1)
            results = pipe.execute()
            current_count = int(results[1])
            if current_count >= limit:
                self._r.zrem(rkey, member)
                oldest = self._r.zrange(rkey, 0, 0, withscores=True)
                if oldest:
                    retry_after = max(1, int(window_seconds - (now - float(oldest[0][1]))))
                else:
                    retry_after = max(1, int(window_seconds))
                return False, retry_after
            return True, 0
        except Exception as exc:
            logger.warning("Redis rate limiter error (%s); using in-memory fallback", exc)
            return self._fallback.allow(key, limit, window_seconds)

    def reset(self):
        self._fallback.reset()
        try:
            keys = list(self._r.scan_iter(match=f"{self._prefix}:*"))
            if keys:
                self._r.delete(*keys)
        except Exception as exc:
            logger.warning("Redis rate limiter reset error: %s", exc)


def create_rate_limiter(redis_url=None):
    if redis_url:
        try:
            import redis

            client = redis.Redis.from_url(redis_url, socket_connect_timeout=2, socket_timeout=2)
            client.ping()
            logger.info("RedisSlidingWindowRateLimiter initialized")
            return RedisSlidingWindowRateLimiter(client)
        except Exception as exc:
            logger.warning("Redis unavailable for rate limiter (%s); using in-memory limiter", exc)
    return SlidingWindowRateLimiter()


limiter = create_rate_limiter(Config.REDIS_URL)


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
