"""
StateStore abstraction for per-attempt proctoring state.
Supports bounded InMemoryStateStore (default) and RedisStateStore when REDIS_URL
is configured, allowing safe multi-worker Gunicorn scaling.
"""
import json
import logging
import time
from collections import OrderedDict
from threading import Lock

logger = logging.getLogger(__name__)


class StateStore:
    def get_state(self, attempt_id) -> dict:
        raise NotImplementedError

    def update_state(self, attempt_id, updates: dict) -> None:
        raise NotImplementedError

    def try_acquire_cooldown(self, attempt_id, event_type: str, cooldown_seconds: float, now: float = None) -> bool:
        raise NotImplementedError

    def increment_counter(self, attempt_id, counter_name: str, now: float = None) -> int:
        raise NotImplementedError

    def reset_counter(self, attempt_id, counter_name: str) -> None:
        raise NotImplementedError

    def get_cached_embedding(self, attempt_id):
        raise NotImplementedError

    def set_cached_embedding(self, attempt_id, embedding) -> None:
        raise NotImplementedError

    def clear_attempt(self, attempt_id) -> None:
        raise NotImplementedError

    def stats(self) -> dict:
        raise NotImplementedError


class InMemoryStateStore(StateStore):
    """Thread-safe, bounded LRU + TTL in-memory proctoring state store."""

    _MISSING = object()

    def __init__(self, ttl_seconds: int = 5400, max_entries: int = 1000):
        self._lock = Lock()
        self._ttl = ttl_seconds
        self._max_entries = max_entries
        self._entries = OrderedDict()

    def _evict_expired_locked(self, now: float):
        cutoff = now - self._ttl
        expired = [aid for aid, entry in self._entries.items() if entry["touched"] < cutoff]
        for aid in expired:
            self._entries.pop(aid, None)

        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)

    def _get_or_create_locked(self, attempt_id, now: float):
        self._evict_expired_locked(now)
        entry = self._entries.get(attempt_id)
        if entry is None:
            entry = {
                "data": {},
                "cooldowns": {},
                "counters": {},
                "embedding": self._MISSING,
                "touched": now,
            }
            self._entries[attempt_id] = entry
        else:
            entry["touched"] = now
            self._entries.move_to_end(attempt_id)
        return entry

    def get_state(self, attempt_id) -> dict:
        now = time.time()
        with self._lock:
            self._evict_expired_locked(now)
            entry = self._entries.get(attempt_id)
            if entry is None:
                return {}
            entry["touched"] = now
            self._entries.move_to_end(attempt_id)
            return dict(entry["data"])

    def update_state(self, attempt_id, updates: dict) -> None:
        now = time.time()
        with self._lock:
            entry = self._get_or_create_locked(attempt_id, now)
            entry["data"].update(updates)

    def try_acquire_cooldown(self, attempt_id, event_type: str, cooldown_seconds: float, now: float = None) -> bool:
        ts = time.time() if now is None else now
        with self._lock:
            entry = self._get_or_create_locked(attempt_id, ts)
            last_ts = entry["cooldowns"].get(event_type, 0.0)
            if cooldown_seconds <= 0 or ts - last_ts >= cooldown_seconds:
                entry["cooldowns"][event_type] = ts
                return True
            return False

    def increment_counter(self, attempt_id, counter_name: str, now: float = None) -> int:
        ts = time.time() if now is None else now
        with self._lock:
            entry = self._get_or_create_locked(attempt_id, ts)
            new_val = entry["counters"].get(counter_name, 0) + 1
            entry["counters"][counter_name] = new_val
            return new_val

    def reset_counter(self, attempt_id, counter_name: str) -> None:
        now = time.time()
        with self._lock:
            entry = self._entries.get(attempt_id)
            if entry is not None:
                entry["counters"].pop(counter_name, None)
                entry["touched"] = now

    def get_cached_embedding(self, attempt_id):
        """Return (hit: bool, value). hit=False means cache miss."""
        now = time.time()
        with self._lock:
            self._evict_expired_locked(now)
            entry = self._entries.get(attempt_id)
            if entry is None or entry["embedding"] is self._MISSING:
                return False, None
            entry["touched"] = now
            return True, entry["embedding"]

    def set_cached_embedding(self, attempt_id, embedding) -> None:
        now = time.time()
        with self._lock:
            entry = self._get_or_create_locked(attempt_id, now)
            entry["embedding"] = embedding

    def clear_attempt(self, attempt_id) -> None:
        with self._lock:
            self._entries.pop(attempt_id, None)

    def stats(self) -> dict:
        with self._lock:
            return {
                "backend": "memory",
                "tracked_attempts": len(self._entries),
                "max_entries": self._max_entries,
                "ttl_seconds": self._ttl,
            }


class RedisStateStore(StateStore):
    """Multi-worker safe Redis-backed proctoring state store."""

    _NONE_SENTINEL = "__SECUREEXAM_NONE__"

    def __init__(self, redis_client, ttl_seconds: int = 5400, prefix: str = "proctor"):
        self._r = redis_client
        self._ttl = int(ttl_seconds)
        self._prefix = prefix

    def _state_key(self, attempt_id):
        return f"{self._prefix}:{attempt_id}:state"

    def _counters_key(self, attempt_id):
        return f"{self._prefix}:{attempt_id}:counters"

    def _emb_key(self, attempt_id):
        return f"{self._prefix}:{attempt_id}:embedding"

    def _cooldown_key(self, attempt_id, event_type):
        return f"{self._prefix}:{attempt_id}:cd:{event_type}"

    def _cooldown_index_key(self, attempt_id):
        return f"{self._prefix}:{attempt_id}:cd_keys"

    def get_state(self, attempt_id) -> dict:
        key = self._state_key(attempt_id)
        raw = self._r.hgetall(key) or {}
        if not raw:
            return {}
        self._r.expire(key, self._ttl)
        out = {}
        for k, v in raw.items():
            dk = k.decode("utf-8") if isinstance(k, bytes) else k
            dv = v.decode("utf-8") if isinstance(v, bytes) else v
            try:
                out[dk] = json.loads(dv)
            except Exception:
                out[dk] = dv
        return out

    def update_state(self, attempt_id, updates: dict) -> None:
        if not updates:
            return
        key = self._state_key(attempt_id)
        mapping = {k: json.dumps(v) for k, v in updates.items()}
        self._r.hset(key, mapping=mapping)
        self._r.expire(key, self._ttl)

    def try_acquire_cooldown(self, attempt_id, event_type: str, cooldown_seconds: float, now: float = None) -> bool:
        key = self._cooldown_key(attempt_id, event_type)
        idx_key = self._cooldown_index_key(attempt_id)
        if cooldown_seconds <= 0:
            self._r.set(key, "1", ex=self._ttl)
            self._r.sadd(idx_key, key)
            self._r.expire(idx_key, self._ttl)
            return True
        px_ms = max(1, int(cooldown_seconds * 1000))
        acquired = bool(self._r.set(key, "1", px=px_ms, nx=True))
        if acquired:
            self._r.sadd(idx_key, key)
            self._r.expire(idx_key, self._ttl)
        return acquired

    def increment_counter(self, attempt_id, counter_name: str, now: float = None) -> int:
        key = self._counters_key(attempt_id)
        val = int(self._r.hincrby(key, counter_name, 1))
        self._r.expire(key, self._ttl)
        return val

    def reset_counter(self, attempt_id, counter_name: str) -> None:
        key = self._counters_key(attempt_id)
        self._r.hdel(key, counter_name)
        self._r.expire(key, self._ttl)

    def get_cached_embedding(self, attempt_id):
        key = self._emb_key(attempt_id)
        raw = self._r.get(key)
        if raw is None:
            return False, None
        dv = raw.decode("utf-8") if isinstance(raw, bytes) else raw
        self._r.expire(key, self._ttl)
        if dv == self._NONE_SENTINEL:
            return True, None
        return True, json.loads(dv)

    def set_cached_embedding(self, attempt_id, embedding) -> None:
        key = self._emb_key(attempt_id)
        payload = self._NONE_SENTINEL if embedding is None else json.dumps(embedding)
        self._r.set(key, payload, ex=self._ttl)

    def clear_attempt(self, attempt_id) -> None:
        idx_key = self._cooldown_index_key(attempt_id)
        keys = [self._state_key(attempt_id), self._counters_key(attempt_id), self._emb_key(attempt_id), idx_key]
        members = self._r.smembers(idx_key) or ()
        for m in members:
            keys.append(m.decode("utf-8") if isinstance(m, bytes) else m)
        if keys:
            self._r.delete(*keys)

    def stats(self) -> dict:
        return {
            "backend": "redis",
            "ttl_seconds": self._ttl,
        }


def create_state_store(redis_url=None, ttl_seconds: int = 5400, max_entries: int = 1000) -> StateStore:
    """Return RedisStateStore if REDIS_URL is configured and reachable; else InMemoryStateStore."""
    if redis_url:
        try:
            import redis

            client = redis.Redis.from_url(redis_url, socket_connect_timeout=2, socket_timeout=2)
            client.ping()
            logger.info("RedisStateStore initialized")
            return RedisStateStore(client, ttl_seconds=ttl_seconds)
        except Exception as exc:
            logger.warning("Redis unavailable (%s); falling back to InMemoryStateStore", exc)
    return InMemoryStateStore(ttl_seconds=ttl_seconds, max_entries=max_entries)
