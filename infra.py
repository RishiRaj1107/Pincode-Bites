"""Small thread-safe helpers: TTL cache, throttle, rate limiter."""

import logging
import threading
import time
from collections import defaultdict, deque

log = logging.getLogger(__name__)


class TTLCache:
    """Cache with expiry, one load per key at a time, and stale-if-error."""
    # TTL = "time to live": how long a saved result stays fresh.

    def __init__(self, ttl, max_entries=200, stale_grace=0, clock=time.monotonic):
        # ttl: default seconds an entry stays fresh
        # max_entries: the most entries kept at once
        # stale_grace: extra seconds an expired entry may still be served if reloading fails
        # clock: the stopwatch (a parameter so tests can fake time)
        self._ttl, self._max, self._grace, self._clock = ttl, max_entries, stale_grace, clock
        self._data = {}    # key -> (stored_at, ttl, value)
        self._locks = {}   # key -> Lock (one lock per key, so one load per key at a time)
        self._lock = threading.Lock()   # protects _data and _locks while they are edited
        self.hits = 0      # public counters, shown by /health
        self.misses = 0

    def _age(self, entry):
        # entry[0] is the time it was stored, so age = now minus that.
        return self._clock() - entry[0]

    def _fresh(self, entry):
        # Fresh = exists AND younger than its own ttl (entry[1]).
        return entry is not None and self._age(entry) < entry[1]

    def _store(self, key, value, ttl):
        with self._lock:                     # one thread at a time edits the dictionary
            self._data[key] = (self._clock(), ttl, value)
            # Remove entries that are past their ttl plus the grace period.
            # list(...) makes a copy, because we delete while looping.
            for k, entry in list(self._data.items()):
                if self._age(entry) >= entry[1] + self._grace:
                    del self._data[k]
            # Still too many? Remove the oldest (smallest stored_at) until it fits.
            while len(self._data) > self._max:
                del self._data[min(self._data, key=lambda k: self._data[k][0])]

    def get_or_load(self, key, loader, ttl_for=None):
        """Return (value, meta). meta has hit, stale and age_seconds."""
        # loader is a function to run only if needed; ttl_for optionally picks a
        # custom lifetime based on the loaded value.

        # Fast path: no lock needed just to read.
        entry = self._data.get(key)
        if self._fresh(entry):
            self.hits += 1
            return entry[2], {"hit": True, "stale": False, "age_seconds": int(self._age(entry))}

        # Slow path: get this key's own lock. The general lock makes sure two threads
        # don't create two different locks for the same key.
        with self._lock:
            key_lock = self._locks.setdefault(key, threading.Lock())
        with key_lock:          # only one thread per key gets past this line at a time
            entry = self._data.get(key)  # another thread may have loaded it while we waited
            if self._fresh(entry):
                self.hits += 1
                return entry[2], {"hit": True, "stale": False, "age_seconds": int(self._age(entry))}
            try:
                value = loader()                 # the slow work (the real search)
            except Exception as exc:
                # Loading failed. If there is no old entry, or it is too old even for
                # the grace period, pass the error on.
                if entry is None or self._age(entry) >= entry[1] + self._grace:
                    raise
                # Otherwise serve the old (expired) entry and flag it as stale.
                log.warning("serving stale %r after load failure: %s", key, exc)
                return entry[2], {"hit": True, "stale": True, "age_seconds": int(self._age(entry))}
            # Success: save it, with a custom ttl if ttl_for was given.
            self._store(key, value, ttl_for(value) if ttl_for else self._ttl)
            self.misses += 1
            return value, {"hit": False, "stale": False, "age_seconds": 0}

    def stats(self):
        return {"entries": len(self._data), "hits": self.hits, "misses": self.misses}


class Throttle:
    """Keeps a minimum gap between calls (Nominatim allows about 1 request per second)."""

    def __init__(self, min_interval, clock=time.monotonic, sleep=time.sleep):
        # min_interval: the smallest allowed gap between call start times, in seconds.
        # clock and sleep are parameters so tests can fake them.
        self._interval, self._clock, self._sleep = min_interval, clock, sleep
        self._ready_at = 0.0          # earliest time the next call may start
        self._lock = threading.Lock() # makes waiting threads queue up one by one

    def wait(self):
        # Call this just before the real request. It returns when it is your turn.
        with self._lock:
            now = self._clock()
            if now < self._ready_at:                 # too early?
                self._sleep(self._ready_at - now)    # sleep the remaining time (others queue behind us)
                now = self._clock()                  # read the time again after waking
            self._ready_at = now + self._interval    # the next call must wait one gap from now


class RateLimiter:
    """Allows `limit` calls per `window` seconds for each key."""
    # The key is the visitor's IP address (set in app.py).

    def __init__(self, limit, window, clock=time.monotonic):
        self._limit, self._window, self._clock = limit, window, clock
        self._hits = defaultdict(deque)   # key -> timestamps of recent requests (a new empty one is created automatically)
        self._lock = threading.Lock()

    def allow(self, key):
        now = self._clock()
        with self._lock:
            hits = self._hits[key]
            # Forget requests older than the window (oldest is at the left end).
            while hits and now - hits[0] > self._window:
                hits.popleft()
            # Already at the limit within the window? Refuse. A refused request is not recorded.
            if len(hits) >= self._limit:
                return False
            hits.append(now)              # record this request
            return True