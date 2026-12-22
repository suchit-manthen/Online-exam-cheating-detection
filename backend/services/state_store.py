"""
StateStore abstraction for per-attempt proctoring state.
Currently uses bounded InMemoryStateStore with TTL eviction.
To scale across multiple Gunicorn workers later, add RedisStateStore
following Section 5 of the improvement plan — no changes needed in routes.
"""
import time
from collections import OrderedDict
from threading import Lock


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


class InMemoryStateStore(StateStore):
    """Thread-safe, bounded LRU + TTL in-memory proctoring state store."""

    _MISSING = object()

    def __init__(self, ttl_seconds: int = 5400, max_entries: int = 1000):
        self._lock = Lock()
        self._ttl = ttl_seconds
        self._max_entries = max_entries
        self._entries = OrderedDict()  # attempt_id -> {"data": dict, "cooldowns": dict, "counters": dict, "embedding": obj, "touched": float}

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
            if ts - last_ts >= cooldown_seconds:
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
                "tracked_attempts": len(self._entries),
                "max_entries": self._max_entries,
                "ttl_seconds": self._ttl,
            }
