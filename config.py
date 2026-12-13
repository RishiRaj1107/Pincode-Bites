"""Settings. Edit the values here. HOST, PORT, OPEN_BROWSER and CONTACT can also come from PB_* environment variables."""

import os

HOST = os.getenv("PB_HOST", "127.0.0.1")
PORT = int(os.getenv("PB_PORT", "8765"))
OPEN_BROWSER = os.getenv("PB_OPEN_BROWSER", "1") == "1"
CONTACT = os.getenv("PB_CONTACT", "local demo, set PB_CONTACT to your email")  # Nominatim asks for this

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
OVERPASS_URLS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]
NOMINATIM_INTERVAL = 1.1  # seconds between Nominatim calls

MAX_ATTEMPTS = 3
BACKOFF = 2          # seconds, doubled after each failed attempt
SOCKET_TIMEOUT = 60
OVERPASS_TIMEOUT = 50
MAX_UPSTREAM = 2     # simultaneous calls to the map services

# Search area in degrees (1 degree is about 111 km)
MAX_SPAN = 0.15       # larger boxes are replaced
HALF_SPAN = 0.10      # half-size of the replacement box
MIN_HALF_SPAN = 0.04  # smaller boxes are padded to this
DEDUPE_METERS = 50

RESULT_TTL = 3600     # seconds
EMPTY_TTL = 120       # empty results may be a temporary failure
GEOCODE_TTL = 7 * 86400
STALE_GRACE = 86400   # expired entries can still be served if the map service is down
CACHE_MAX = 200

RATE_LIMIT = 10       # requests per IP ...
RATE_WINDOW = 60      # ... per this many seconds