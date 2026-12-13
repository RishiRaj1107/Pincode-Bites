"""Browser app: enter a pincode, browse restaurants, download CSV or JSON.

Run:  python app.py      then open http://127.0.0.1:8765
"""

import csv
import io
import json
import logging
import mimetypes
import re
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import config
import restaurants_by_pincode as core      # the search logic (Nominatim + Overpass)
from infra import RateLimiter, TTLCache    # cache and per-visitor request limiter

log = logging.getLogger("app")
STATIC = Path(__file__).resolve().parent / "static"   # folder holding index.html, app.js, styles.css

# Three shared objects, created once when the program starts.
# GEO_CACHE:    pincode -> map rectangle (kept 7 days, it rarely changes)
# RESULT_CACHE: pincode -> restaurant list (kept 1 hour)
# LIMITER:      allows 10 requests per minute per visitor IP
GEO_CACHE = TTLCache(config.GEOCODE_TTL, config.CACHE_MAX, config.STALE_GRACE)
RESULT_CACHE = TTLCache(config.RESULT_TTL, config.CACHE_MAX, config.STALE_GRACE)
LIMITER = RateLimiter(config.RATE_LIMIT, config.RATE_WINDOW)


def _geocode(pincode):
    # Cached version of core.geocode_pincode. get_or_load returns (value, meta);
    # [0] keeps just the value (the area dictionary).
    return GEO_CACHE.get_or_load(pincode, lambda: core.geocode_pincode(pincode))[0]


def lookup(pincode):
    """Cached search. Returns (payload, cache_meta)."""
    pincode = core.validate_pincode(pincode)       # raises SearchError if it is not 6 digits
    return RESULT_CACHE.get_or_load(
        pincode,
        # Only runs on a cache miss. _geocode is passed in so the area is cached too.
        lambda: core.find_restaurants(pincode, _geocode),
        # Choose how long to keep this result: 1 hour normally, but only 2 minutes
        # if it is empty (an empty list may just be a temporary map-service problem).
        ttl_for=lambda result: config.RESULT_TTL if result["count"] else config.EMPTY_TTL,
    )


# Matches phone-number-like text, e.g. "+91 98765-43210" or "(022) 1234 5678".
_PHONE_LIKE = re.compile(r"[+\-]?[0-9][0-9\s().\-]*")


def safe_cell(value):
    """Stop spreadsheet formula injection: text starting with = + - @ gets a leading quote."""
    # Excel treats a cell starting with = + - @ as a formula, so a malicious restaurant
    # name like "=HYPERLINK(...)" could run when someone opens the CSV.
    if not isinstance(value, str) or not value or value[0] not in "=+-@\t\r":
        return value                                   # normal text: leave it alone
    # Phone numbers legitimately start with "+", so leave those; otherwise add a ' in front
    # so the spreadsheet shows it as plain text.
    return value if _PHONE_LIKE.fullmatch(value) else "'" + value


def csv_bytes(payload):
    buffer = io.StringIO()                              # an in-memory text "file"
    # fieldnames fixes the column order; extrasaction="ignore" skips any extra keys
    writer = csv.DictWriter(buffer, fieldnames=core.EXPORT_FIELDS, extrasaction="ignore")
    writer.writeheader()                               # first row: column names
    for place in payload["restaurants"]:
        writer.writerow({key: safe_cell(value) for key, value in place.items()})
    return buffer.getvalue().encode("utf-8-sig")  # BOM so Excel reads UTF-8


class Handler(BaseHTTPRequestHandler):
    # One Handler object is created per incoming request. do_GET runs for every GET request.
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)             # split the path from the ?query part
        params = urllib.parse.parse_qs(parsed.query)          # "?pincode=412307" -> {"pincode": ["412307"]}
        try:
            # Simple router: decide what to do based on the URL path.
            if parsed.path in ("/", "/index.html"):
                self._file("index.html")                      # the page itself
            elif parsed.path.startswith("/static/"):
                self._file(parsed.path[len("/static/"):])     # app.js, styles.css, etc.
            elif parsed.path == "/api/search":
                self._search(params)                          # JSON restaurant list
            elif parsed.path == "/api/export":
                self._export(params)                          # CSV or JSON download
            elif parsed.path == "/health":
                # Cache counters, useful for checking hits and misses.
                self._json({"status": "ok", "results": RESULT_CACHE.stats(), "geocode": GEO_CACHE.stats()})
            else:
                self.send_error(404)
        except (BrokenPipeError, ConnectionResetError):
            pass  # the browser closed the tab
        except Exception:
            # Safety net: log the full error for you, but show the user a plain message.
            log.exception("unhandled error for %s", self.path)
            self._json({"error": "Something went wrong. Please try again."}, 500)

    # Gatekeeper for a search
    def _lookup(self, params):
        """Returns (payload, meta), or None after sending the error response."""
        # Step 1: rate limit by the visitor's IP address.
        if not LIMITER.allow(self.client_address[0]):
            self._json({"error": "Too many requests. Please wait a minute."}, 429)
            return None
        # Step 2: read ?pincode=... (empty string if missing).
        pincode = (params.get("pincode") or [""])[0]
        started = time.perf_counter()                         # start a stopwatch for the log line
        try:
            payload, meta = lookup(pincode)                   # cached search (may call the map services)
        except core.SearchError as exc:
            # Expected errors: bad pincode (400), not found (404), map service busy (503).
            log.info("search pin=%r failed: %s", pincode, exc)
            self._json({"error": str(exc)}, exc.status)
            return None
        # Turn the meta flags into one readable label for logs and the response header.
        meta["label"] = "STALE" if meta["stale"] else "HIT" if meta["hit"] else "MISS"
        log.info("search pin=%s cache=%s places=%d %dms", pincode, meta["label"],
                 payload["count"], (time.perf_counter() - started) * 1000)
        return payload, meta

    #It calls _lookup, which validates the pincode, applies the rate limit and checks the cache
    def _search(self, params):
        result = self._lookup(params)
        if result:                                            # None means an error was already sent
            payload, meta = result
            # X-Cache says HIT/MISS/STALE; Age says how old the cached result is (seconds).
            self._json(payload, headers={"X-Cache": meta["label"], "Age": meta["age_seconds"]})

    #It reads format from the URL and defaults to csv
    def _export(self, params):
        fmt = (params.get("format") or ["csv"])[0].strip().lower()   # default is csv
        if fmt not in ("csv", "json"):
            self._json({"error": "format must be csv or json"}, 400)
            return
        result = self._lookup(params)       # same rate limit and cache as a normal search
        if not result:
            return
        payload = result[0]
        filename = f"restaurants_{payload['pincode']}.{fmt}"
        if fmt == "json":
            self._send(json.dumps(payload, ensure_ascii=False, indent=2).encode(), "application/json", filename=filename)
        else:
            self._send(csv_bytes(payload), "text/csv", filename=filename)
    #This serves files from the static folder.
    def _file(self, relative):
        # Serve a file from the static folder.
        path = (STATIC / relative).resolve()      # resolve() removes any "../" tricks
        if STATIC not in path.parents:
            self.send_error(403)                  # security: refuse files outside the static folder
        elif not path.is_file():
            self.send_error(404)
        else:
            mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"   # e.g. text/css
            # no-cache: the browser re-checks each time, so edits show up on refresh.
            self._send(path.read_bytes(), mime, headers={"Cache-Control": "no-cache"})

    # It converts a dictionary to JSON bytes and hands it to _send with the type application/json
    def _json(self, payload, status=200, headers=None):
        # Convert a Python dictionary to JSON bytes and send it.
        self._send(json.dumps(payload, ensure_ascii=False).encode(), "application/json", status, headers=headers)

    # Writes one complete HTTP reply to the browser: status, headers, then the body.
    def _send(self, body, content_type, status=200, filename=None, headers=None):
        # Every reply goes through here: status line, headers, then the body.
        self.send_response(status)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))       # size in bytes
        if filename:
            # Makes the browser download the reply as a file instead of showing it.
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        for key, value in (headers or {}).items():               # any extra headers
            self.send_header(key, str(value))
        self.end_headers()                                       # blank line: headers are finished
        self.wfile.write(body)                                   # now send the body

    # Changes how the server logs requests.
    def log_message(self, format, *args):
        # Replace the default noisy access log with a quiet debug-level one.
        log.debug("%s %s", self.address_string(), format % args)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    # ThreadingHTTPServer handles each request in its own thread, which is why the
    # caches, throttle and limiter all use locks.
    server = ThreadingHTTPServer((config.HOST, config.PORT), Handler)
    url = f"http://{config.HOST}:{config.PORT}"
    log.info("Pincode Bites running at %s (Ctrl+C to stop)", url)
    if config.OPEN_BROWSER:
        # Open the browser 0.6 s later, after the server has started listening.
        threading.Timer(0.6, webbrowser.open, args=[url]).start()
    try:
        server.serve_forever()                  # run until stopped
    except KeyboardInterrupt:
        log.info("shutting down")               # Ctrl+C
    finally:
        server.server_close()                   # always release the port


if __name__ == "__main__":
    main()      # runs only when you start this file directly, not when it is imported