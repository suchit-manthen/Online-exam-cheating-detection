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

    def reset_cooldown(self, attempt_id, event_type: str) -> None:
        raise NotImplementedError

    def increment_counter(self, attempt_id, counter_name: str, now: float = None, delta: int = 1) -> int:
        raise NotImplementedError

    def drain_counter(self, attempt_id, counter_name: str) -> int:
        raise NotImplementedError

    def reset_counter(self, attempt_id, counter_name: str) -> None:
        raise NotImplementedError

    def get_cached_embedding(self, attempt_id):
        raise NotImplementedError

    def set_cached_embedding(self, attempt_id, embedding) -> None:
        raise NotImplementedError

    def clear_attempt(self, attempt_id) -> None:
        raise NotImplementedError

    def revoke_token(self, jti: str, ttl_seconds: int) -> None:
        raise NotImplementedError

    def is_token_revoked(self, jti: str) -> bool:
        raise NotImplementedError

    def stats(self) -> dict:
        raise NotImplementedError


class InMemoryStateStore(StateStore):
    """Thread-safe, bounded LRU + TTL in-memory proctoring state store."""

    _MISSING = object()

    def __init__(self, ttl_seconds: int = 5400, max_entries: int = 1000, max_revoked_tokens: int = 50000):
        self._lock = Lock()
        self._ttl = ttl_seconds
        self._max_entries = max_entries
        self._max_revoked_tokens = max_revoked_tokens
        self._entries = OrderedDict()
        self._revoked_tokens = {}

    def _evict_expired_locked(self, now: float):
        cutoff = now - self._ttl
        expired = [aid for aid, entry in self._entries.items() if entry["touched"] < cutoff]
        for aid in expired:
            self._entries.pop(aid, None)

        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)

    def _evict_expired_tokens_locked(self, now: float):
        expired = [jti for jti, exp in self._revoked_tokens.items() if exp <= now]
        for jti in expired:
            self._revoked_tokens.pop(jti, None)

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
            if cooldown_seconds <= 0:
                entry["cooldowns"].pop(event_type, None)
                return True
            last_ts = entry["cooldowns"].get(event_type, 0.0)
            if ts - last_ts >= cooldown_seconds:
                entry["cooldowns"][event_type] = ts
                return True
            return False

    def reset_cooldown(self, attempt_id, event_type: str) -> None:
        now = time.time()
        with self._lock:
            entry = self._entries.get(attempt_id)
            if entry is not None:
                entry["cooldowns"].pop(event_type, None)
                entry["touched"] = now

    def increment_counter(self, attempt_id, counter_name: str, now: float = None, delta: int = 1) -> int:
        ts = time.time() if now is None else now
        inc = int(delta)
        with self._lock:
            entry = self._get_or_create_locked(attempt_id, ts)
            new_val = entry["counters"].get(counter_name, 0) + inc
            entry["counters"][counter_name] = new_val
            return new_val

    def drain_counter(self, attempt_id, counter_name: str) -> int:
        now = time.time()
        with self._lock:
            entry = self._entries.get(attempt_id)
            if entry is None:
                return 0
            entry["touched"] = now
            self._entries.move_to_end(attempt_id)
            val = int(entry["counters"].pop(counter_name, 0) or 0)
            return max(0, val)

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

    def revoke_token(self, jti: str, ttl_seconds: int) -> None:
        if not jti:
            return
        ttl = max(1, int(ttl_seconds))
        now = time.time()
        with self._lock:
            self._evict_expired_tokens_locked(now)
            self._revoked_tokens[jti] = now + ttl
            if len(self._revoked_tokens) > self._max_revoked_tokens:
                overflow = len(self._revoked_tokens) - self._max_revoked_tokens
                oldest = sorted(self._revoked_tokens.items(), key=lambda kv: kv[1])
                for old_jti, _ in oldest[:overflow]:
                    self._revoked_tokens.pop(old_jti, None)

    def is_token_revoked(self, jti: str) -> bool:
        if not jti:
            return False
        now = time.time()
        with self._lock:
            exp = self._revoked_tokens.get(jti)
            if exp is None:
                return False
            if exp <= now:
                self._revoked_tokens.pop(jti, None)
                return False
            return True

    def stats(self) -> dict:
        with self._lock:
            return {
                "backend": "memory",
                "tracked_attempts": len(self._entries),
                "max_entries": self._max_entries,
                "ttl_seconds": self._ttl,
            }


class RedisStateStore(StateStore):
    """Multi-worker safe Redis-backed proctoring state store with in-memory fallback."""

    _NONE_SENTINEL = "__SECUREEXAM_NONE__"
    _DRAIN_COUNTER_LUA = """
    local raw = redis.call('HGET', KEYS[1], ARGV[1])
    local val = tonumber(raw) or 0
    if val <= 0 then
        redis.call('HDEL', KEYS[1], ARGV[1])
        return 0
    end
    local rem = redis.call('HINCRBY', KEYS[1], ARGV[1], -val)
    if rem <= 0 then
        redis.call('HDEL', KEYS[1], ARGV[1])
    end
    redis.call('EXPIRE', KEYS[1], tonumber(ARGV[2]))
    return val
    """

    def __init__(self, redis_client, ttl_seconds: int = 5400, prefix: str = "proctor", max_entries: int = 1000):
        self._r = redis_client
        self._ttl = int(ttl_seconds)
        self._prefix = prefix
        self._fallback = InMemoryStateStore(ttl_seconds=ttl_seconds, max_entries=max_entries)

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

    def _revoked_token_key(self, jti: str):
        return f"{self._prefix}:revoked_jti:{jti}"

    def get_state(self, attempt_id) -> dict:
        key = self._state_key(attempt_id)
        try:
            raw = self._r.hgetall(key) or {}
            if not raw:
                return self._fallback.get_state(attempt_id)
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
        except Exception as exc:
            logger.warning("Redis state store get_state error (%s); using in-memory fallback", exc)
            return self._fallback.get_state(attempt_id)

    def update_state(self, attempt_id, updates: dict) -> None:
        if not updates:
            return
        key = self._state_key(attempt_id)
        try:
            mapping = {k: json.dumps(v) for k, v in updates.items()}
            self._r.hset(key, mapping=mapping)
            self._r.expire(key, self._ttl)
        except Exception as exc:
            logger.warning("Redis state store update_state error (%s); using in-memory fallback", exc)
            self._fallback.update_state(attempt_id, updates)

    def try_acquire_cooldown(self, attempt_id, event_type: str, cooldown_seconds: float, now: float = None) -> bool:
        key = self._cooldown_key(attempt_id, event_type)
        idx_key = self._cooldown_index_key(attempt_id)
        try:
            if cooldown_seconds <= 0:
                self._r.delete(key)
                if hasattr(self._r, "srem"):
                    self._r.srem(idx_key, key)
                return True
            px_ms = max(1, int(cooldown_seconds * 1000))
            acquired = bool(self._r.set(key, "1", px=px_ms, nx=True))
            if acquired:
                self._r.sadd(idx_key, key)
                self._r.expire(idx_key, self._ttl)
            return acquired
        except Exception as exc:
            logger.warning("Redis state store try_acquire_cooldown error (%s); using in-memory fallback", exc)
            return self._fallback.try_acquire_cooldown(attempt_id, event_type, cooldown_seconds, now=now)

    def reset_cooldown(self, attempt_id, event_type: str) -> None:
        key = self._cooldown_key(attempt_id, event_type)
        idx_key = self._cooldown_index_key(attempt_id)
        try:
            self._r.delete(key)
            if hasattr(self._r, "srem"):
                self._r.srem(idx_key, key)
        except Exception as exc:
            logger.warning("Redis state store reset_cooldown error (%s); using in-memory fallback", exc)
            self._fallback.reset_cooldown(attempt_id, event_type)

    def increment_counter(self, attempt_id, counter_name: str, now: float = None, delta: int = 1) -> int:
        key = self._counters_key(attempt_id)
        inc = int(delta)
        try:
            val = int(self._r.hincrby(key, counter_name, inc))
            self._r.expire(key, self._ttl)
            return val
        except Exception as exc:
            logger.warning("Redis state store increment_counter error (%s); using in-memory fallback", exc)
            return self._fallback.increment_counter(attempt_id, counter_name, now=now, delta=inc)

    def drain_counter(self, attempt_id, counter_name: str) -> int:
        key = self._counters_key(attempt_id)
        fallback_val = self._fallback.drain_counter(attempt_id, counter_name)
        try:
            if hasattr(self._r, "eval"):
                res = self._r.eval(self._DRAIN_COUNTER_LUA, 1, key, counter_name, self._ttl)
                return max(0, int(res or 0)) + fallback_val
            raw = self._r.hget(key, counter_name)
            val = int(raw.decode("utf-8") if isinstance(raw, bytes) else raw) if raw is not None else 0
            if val <= 0:
                return fallback_val
            rem = int(self._r.hincrby(key, counter_name, -val))
            if rem <= 0:
                self._r.hdel(key, counter_name)
            self._r.expire(key, self._ttl)
            return val + fallback_val
        except Exception as exc:
            logger.warning("Redis state store drain_counter error (%s); using in-memory fallback", exc)
            return fallback_val

    def reset_counter(self, attempt_id, counter_name: str) -> None:
        key = self._counters_key(attempt_id)
        try:
            self._r.hdel(key, counter_name)
            self._r.expire(key, self._ttl)
        except Exception as exc:
            logger.warning("Redis state store reset_counter error (%s); using in-memory fallback", exc)
        self._fallback.reset_counter(attempt_id, counter_name)

    def get_cached_embedding(self, attempt_id):
        key = self._emb_key(attempt_id)
        try:
            raw = self._r.get(key)
            if raw is None:
                return self._fallback.get_cached_embedding(attempt_id)
            dv = raw.decode("utf-8") if isinstance(raw, bytes) else raw
            self._r.expire(key, self._ttl)
            if dv == self._NONE_SENTINEL:
                return True, None
            return True, json.loads(dv)
        except Exception as exc:
            logger.warning("Redis state store get_cached_embedding error (%s); using in-memory fallback", exc)
            return self._fallback.get_cached_embedding(attempt_id)

    def set_cached_embedding(self, attempt_id, embedding) -> None:
        key = self._emb_key(attempt_id)
        try:
            payload = self._NONE_SENTINEL if embedding is None else json.dumps(embedding)
            self._r.set(key, payload, ex=self._ttl)
        except Exception as exc:
            logger.warning("Redis state store set_cached_embedding error (%s); using in-memory fallback", exc)
            self._fallback.set_cached_embedding(attempt_id, embedding)

    def clear_attempt(self, attempt_id) -> None:
        self._fallback.clear_attempt(attempt_id)
        idx_key = self._cooldown_index_key(attempt_id)
        keys = [self._state_key(attempt_id), self._counters_key(attempt_id), self._emb_key(attempt_id), idx_key]
        try:
            members = self._r.smembers(idx_key) or ()
            for m in members:
                keys.append(m.decode("utf-8") if isinstance(m, bytes) else m)
            if keys:
                self._r.delete(*keys)
        except Exception as exc:
            logger.warning("Redis state store clear_attempt error (%s)", exc)

    def revoke_token(self, jti: str, ttl_seconds: int) -> None:
        if not jti:
            return
        ttl = max(1, int(ttl_seconds))
        try:
            self._r.set(self._revoked_token_key(jti), "1", ex=ttl)
        except Exception as exc:
            logger.warning("Redis state store revoke_token error (%s); using in-memory fallback", exc)
            self._fallback.revoke_token(jti, ttl)

    def is_token_revoked_strict(self, jti: str) -> bool:
        """Check Redis directly without swallowing connection errors (for DB fallback decisions)."""
        if not jti:
            return False
        if self._r.get(self._revoked_token_key(jti)) is not None:
            return True
        return self._fallback.is_token_revoked(jti)

    def is_token_revoked(self, jti: str) -> bool:
        if not jti:
            return False
        try:
            return self.is_token_revoked_strict(jti)
        except Exception as exc:
            logger.warning("Redis state store is_token_revoked error (%s); using in-memory fallback", exc)
            return self._fallback.is_token_revoked(jti)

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
            return RedisStateStore(client, ttl_seconds=ttl_seconds, max_entries=max_entries)
        except Exception as exc:
            logger.warning("Redis unavailable (%s); falling back to InMemoryStateStore", exc)
    return InMemoryStateStore(ttl_seconds=ttl_seconds, max_entries=max_entries)
