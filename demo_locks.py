import threading
import time

import restaurants_by_pincode as core
from infra import TTLCache, Throttle

T0 = time.monotonic()


def stamp(msg):
    print(f"[{time.monotonic() - T0:4.1f}s] {msg}", flush=True)


def run_users(target, names):
    global T0
    T0 = time.monotonic()
    threads = [threading.Thread(target=target, args=(n,)) for n in names]
    for t in threads:
        t.start()
    for t in threads:
        t.join()


# ---------- Demo 1: only 2 map calls at once (the semaphore) ----------
def fake_http_json(url, method="GET", payload=None):
    stamp(f"    {url}: request RUNNING")
    time.sleep(3)                       # pretend the map service is slow
    return {"ok": True}

core.http_json = fake_http_json         # replace the real network call


def user_semaphore(name):
    stamp(f"{name}: wants to call the map service")
    core.fetch_with_retry([name])
    stamp(f"{name}: finished")

print("DEMO 1: 3 users, 2 slots (MAX_UPSTREAM)")
run_users(user_semaphore, ["user1", "user2", "user3"])


# ---------- Demo 2: same pincode, one search (the per-key lock) ----------
cache = TTLCache(60)


def slow_loader():
    stamp("    >>> the slow search is RUNNING (should appear once)")
    time.sleep(3)
    return ["restaurants"]


def user_cache(name):
    stamp(f"{name}: asks for pincode 412307")
    _, meta = cache.get_or_load("412307", slow_loader)
    stamp(f"{name}: got result, hit={meta['hit']}")

print("\nDEMO 2: 3 users, same pincode")
run_users(user_cache, ["user1", "user2", "user3"])


# ---------- Demo 3: calls spaced 1.1 s apart (the throttle) ----------
throttle = Throttle(1.1)


def user_throttle(name):
    throttle.wait()
    stamp(f"{name}: allowed to call Nominatim")

print("\nDEMO 3: 3 users, throttle of 1.1 s")
run_users(user_throttle, ["user1", "user2", "user3"])