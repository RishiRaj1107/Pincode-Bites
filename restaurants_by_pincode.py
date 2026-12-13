"""Find restaurants inside an Indian pincode area using OpenStreetMap (no API key).

Flow: pincode -> Nominatim (area rectangle) -> Overpass (restaurants inside it)
      -> clean, de-duplicate, measure distance -> sorted list.
The data is whatever volunteers have mapped, so a quiet pincode can come back short.
"""

import http.client
import json
import logging
import math
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import config
from infra import Throttle

log = logging.getLogger(__name__)

PIN_RE = re.compile(r"[1-9][0-9]{5}")  # Indian pincodes never start with 0
# Column order for the CSV download (app.py uses this).
EXPORT_FIELDS = [
    "name", "kind", "cuisine", "address", "phone", "email", "website",
    "description", "osm_url", "lat", "lon", "maps_url", "distance_km",
]

# Shared by every thread:
# _UPSTREAM allows at most MAX_UPSTREAM (2) map calls at the same moment.
# _NOMINATIM_THROTTLE keeps Nominatim calls at least 1.1 seconds apart.
_UPSTREAM = threading.BoundedSemaphore(config.MAX_UPSTREAM)
_NOMINATIM_THROTTLE = Throttle(config.NOMINATIM_INTERVAL)


class SearchError(Exception):
    # An error the user should see. `status` becomes the HTTP status code
    # (400 bad input, 404 not found, and so on).
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


class UpstreamError(SearchError):
    """The map service failed. `retryable` says whether trying again can help."""

    def __init__(self, message, retryable=True):
        super().__init__(message, 503)    # 503 = service unavailable
        self.retryable = retryable        # fetch_with_retry reads this flag


def validate_pincode(value):
    pincode = (value or "").strip()       # None or spaces become an empty string
    if not PIN_RE.fullmatch(pincode):     # fullmatch: the whole text must fit the pattern
        raise SearchError("Enter a valid 6-digit Indian pincode (it cannot start with 0), for example 412307.")
    return pincode


# ---------------------------------------------------------------- HTTP

def http_json(url, method="GET", payload=None):
    # One web request. Returns parsed JSON, or raises UpstreamError.
    # Headers are notes on the request. User-Agent identifies the app, which
    # OpenStreetMap's services require.
    headers = {"Accept": "application/json", "User-Agent": f"pincode-bites/2.0 ({config.CONTACT})"}
    data = None
    if payload is not None:               # POST: convert the dictionary to form data (bytes)
        data = urllib.parse.urlencode(payload).encode("utf-8")
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        # timeout: give up if the server is silent that long
        with urllib.request.urlopen(request, timeout=config.SOCKET_TIMEOUT) as response:
            raw = response.read().decode("utf-8", errors="replace")   # bytes -> text
    except urllib.error.HTTPError as exc:
        # The server replied, but with an error code (404, 429, 503...).
        body = exc.read().decode("utf-8", errors="replace")
        # 429 (too many requests) and 5xx (server trouble) are temporary; 4xx usually are not.
        retryable = exc.code == 429 or exc.code >= 500
        raise UpstreamError(f"Map request failed ({exc.code}): {body[:200]}", retryable) from exc
    except (OSError, http.client.HTTPException) as exc:  # no connection, timeout, reset
        # No reply at all. Usually temporary, so retryable (the default).
        raise UpstreamError(f"Could not reach the map service: {getattr(exc, 'reason', exc)}") from exc
    try:
        return json.loads(raw)            # text -> Python dictionaries and lists
    except ValueError as exc:  # Overpass can answer HTTP 200 with an HTML error page
        raise UpstreamError("Map service returned a non-JSON reply (likely overloaded).") from exc


def fetch_with_retry(urls, method="GET", payload=None, validate=None, throttle=None):
    """Up to MAX_ATTEMPTS tries. Each attempt uses the next mirror, with growing delays."""
    last = None                                   # remembers the most recent error
    for attempt in range(config.MAX_ATTEMPTS):    # attempt = 0, 1, 2
        url = urls[attempt % len(urls)]           # rotate through the mirrors
        try:
            if throttle:
                throttle.wait()                   # wait for our turn (Nominatim only)
            with _UPSTREAM:                       # hold a slot only during the real request
                data = http_json(url, method, payload)
            if validate:
                validate(data)                    # catch errors hidden inside a "successful" reply
            return data                           # success: leave the function and the loop
        except UpstreamError as exc:
            last = exc
            log.warning("upstream attempt %d/%d failed (%s): %s", attempt + 1, config.MAX_ATTEMPTS, url, exc)
            if not exc.retryable:
                break                             # trying again can't help, so stop
            if attempt < config.MAX_ATTEMPTS - 1:
                # Exponential backoff: wait 2 s after the first failure, 4 s after the second.
                time.sleep(config.BACKOFF * 2 ** attempt)
    # Only reached if every attempt failed (a success would have returned above).
    raise UpstreamError(f"The map service is busy. Please try again shortly. ({last})", retryable=False)


def check_overpass(data):
    # Overpass sometimes replies "OK" but includes a remark saying it ran out of
    # time or memory, with partial or empty results. Treat that as a failure to retry.
    if not isinstance(data, dict):
        raise UpstreamError("Unexpected reply from the restaurant search.")
    remark = str(data.get("remark") or "").lower()
    if "runtime error" in remark or "timed out" in remark:
        raise UpstreamError(f"Overpass reported: {remark[:200]}")


# ---------------------------------------------------------------- geocoding

def fit_box(south, north, west, east):
    """Replace oversized boxes and pad tiny ones. Returns (south, north, west, east)."""
    lat_c, lon_c = (south + north) / 2, (west + east) / 2        # centre of the box
    if north - south > config.MAX_SPAN or east - west > config.MAX_SPAN:
        # Too big (probably a whole district): use a fixed-size square around the centre.
        half_lat = half_lon = config.HALF_SPAN
    else:
        # Normal or tiny: keep its size, but never smaller than MIN_HALF_SPAN.
        half_lat = max((north - south) / 2, config.MIN_HALF_SPAN)
        half_lon = max((east - west) / 2, config.MIN_HALF_SPAN)
    return lat_c - half_lat, lat_c + half_lat, lon_c - half_lon, lon_c + half_lon


def geocode_pincode(pincode):
    # Ask Nominatim: "where is this pincode?" and get back a map rectangle.
    query = urllib.parse.urlencode({
        "postalcode": pincode, "country": "India", "format": "json", "addressdetails": 1, "limit": 5,
    })
    # A one-item list: there is only one Nominatim address, so retries reuse it.
    results = fetch_with_retry([f"{config.NOMINATIM_URL}?{query}"])
    if not isinstance(results, list) or not results:
        # The service worked, but doesn't know this pincode. Not an upstream failure.
        raise SearchError(f"No location found for pincode {pincode}.", 404)

    # Prefer a candidate whose postcode is exactly the pincode, else take the top guess.
    # next(generator, None) returns the first match, or None if there isn't one.
    exact = next((r for r in results
                  if str((r.get("address") or {}).get("postcode", "")).replace(" ", "") == pincode), None)
    match = exact or results[0]

    # Nominatim gives the box as four text values: south, north, west, east.
    south, north, west, east = (float(v) for v in match["boundingbox"])
    center_lat, center_lon = (south + north) / 2, (west + east) / 2   # centre BEFORE resizing
    south, north, west, east = fit_box(south, north, west, east)
    return {
        "address": match.get("display_name") or pincode,
        "locality": first(match.get("address") or {}, "city", "town", "village", "suburb", "county"),
        "exact_match": exact is not None,         # False means we used a best guess
        "south": south, "north": north, "west": west, "east": east,
        "center_lat": center_lat, "center_lon": center_lon,
    }


# ---------------------------------------------------------------- restaurants

def build_query(area):
    # Writes the Overpass query. Overpass wants the box as south,west,north,east.
    bbox = f"{area['south']},{area['west']},{area['north']},{area['east']}"
    return (
        # Reply as JSON and stop after OVERPASS_TIMEOUT seconds.
        f"[out:json][timeout:{config.OVERPASS_TIMEOUT}];"
        # nwr = nodes (points), ways (outlines), relations. The ~ means "matches the pattern";
        # ^(restaurant|fast_food)$ matches exactly one of those two values.
        f'nwr["amenity"~"^(restaurant|fast_food)$"]({bbox});'
        # Output the tags, give outlines a centre point, and skip sorting (qt) for speed.
        "out center tags qt;"
    )


def first(tags, *keys):
    """First non-empty value among the given tag names."""
    # *keys collects any number of names. Volunteers tag the same thing in different
    # ways (phone, contact:phone, mobile), so we try each in order.
    return next((str(tags[k]) for k in keys if tags.get(k)), "")


def _address(tags):
    # Leading underscore: an internal helper, only used inside this file.
    if tags.get("addr:full"):                     # a ready-made address wins
        return tags["addr:full"]
    parts = (
        tags.get("addr:housenumber"),
        tags.get("addr:street"),
        first(tags, "addr:suburb", "addr:neighbourhood"),
        first(tags, "addr:city", "addr:town", "addr:village"),
        tags.get("addr:postcode"),
    )
    return ", ".join(p for p in parts if p)       # skip missing parts, join the rest with commas


def haversine_m(lat1, lon1, lat2, lon2):
    """Straight-line distance in meters between two points."""
    # The haversine formula measures distance across the curved surface of the Earth.
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 2 * 6371000 * math.asin(math.sqrt(a))  # 6,371,000 m = Earth's radius


def normalize_element(element, pincode, locality=""):
    """Turn one Overpass element into a clean place dict, or None if it should be skipped."""
    tags = element.get("tags") or {}
    # Skip places that say they belong to a different pincode. Places with no
    # postcode tag are kept, since many are untagged.
    tagged_pin = str(tags.get("addr:postcode", "")).replace(" ", "")
    if tagged_pin and tagged_pin != pincode:
        return None

    name = first(tags, "name", "name:en", "brand")
    address = _address(tags)
    if not name and not address:                  # nothing useful to show
        return None

    # Points carry lat/lon directly. Building outlines ("ways") give a `center` instead.
    point = element if "lat" in element else element.get("center") or {}  # ways have a center
    if point.get("lat") is None or point.get("lon") is None:
        return None
    lat, lon = float(point["lat"]), float(point["lon"])

    website = first(tags, "website", "contact:website", "url")
    if website and not website.startswith(("http://", "https://")):
        website = "https://" + website            # make sure the link is clickable

    # Searching Google Maps by name finds the real listing; unnamed places use the exact point.
    search_text = " ".join(p for p in (name, address or locality, pincode) if p) if name else f"{lat},{lon}"
    return {
        "name": name or "Unnamed restaurant",
        "kind": "fast food" if tags.get("amenity") == "fast_food" else "restaurant",
        # OpenStreetMap writes "indian;chinese" or "north_indian"; make it readable.
        "cuisine": (tags.get("cuisine") or "").replace(";", ", ").replace("_", " "),
        "address": address,
        "phone": first(tags, "phone", "contact:phone", "mobile"),
        "email": first(tags, "email", "contact:email"),
        "website": website,
        "description": first(tags, "description", "description:en"),
        # Link to this object on openstreetmap.org (type is node, way or relation).
        "osm_url": f"https://www.openstreetmap.org/{element.get('type', 'node')}/{element.get('id', '')}",
        "lat": lat,
        "lon": lon,
        "maps_url": "https://www.google.com/maps/search/?" + urllib.parse.urlencode({"api": "1", "query": search_text}),
    }


def dedupe(places, radius_m):
    """Drop same-name places closer than radius_m (a point and its building outline)."""
    detail_fields = ("address", "phone", "email", "website", "description", "cuisine")
    kept = {}                                     # lower-cased name -> list of places we kept
    # Sort so the entry with the most filled-in details is looked at first and survives.
    for place in sorted(places, key=lambda p: sum(bool(p[f]) for f in detail_fields), reverse=True):
        # setdefault: get the list for this name, or create an empty one.
        same_name = kept.setdefault(place["name"].casefold(), [])  # most detailed copy comes first
        # Keep it only if it is farther than radius_m from every same-name place already kept.
        # (Two far-apart branches of one chain both survive.)
        if all(haversine_m(place["lat"], place["lon"], q["lat"], q["lon"]) > radius_m for q in same_name):
            same_name.append(place)
    # Flatten the groups back into one list.
    return [place for group in kept.values() for place in group]


def search_restaurants(pincode, area):
    # 1. Ask Overpass (POST, with retries and the hidden-error check).
    data = fetch_with_retry(config.OVERPASS_URLS, "POST", {"data": build_query(area)}, validate=check_overpass)
    # 2. Clean every raw item; skipped ones become None.
    places = [normalize_element(el, pincode, area["locality"]) for el in data.get("elements") or []]
    # 3. Remove the None entries, then remove duplicates (within DEDUPE_METERS).
    places = dedupe([p for p in places if p], config.DEDUPE_METERS)
    # 4. Distance from the centre of the area, in km with 2 decimals.
    for place in places:
        meters = haversine_m(area["center_lat"], area["center_lon"], place["lat"], place["lon"])
        place["distance_km"] = round(meters / 1000, 2)
    # 5. Nearest first; ties are broken by name, ignoring capitals.
    return sorted(places, key=lambda p: (p["distance_km"], p["name"].casefold()))


def find_restaurants(pincode, geocoder=geocode_pincode):
    # The main entry point. `geocoder` is a parameter so app.py can pass a cached version
    # and tests can pass a fake one.
    pincode = validate_pincode(pincode)           # 1. check the input
    area = geocoder(pincode)                      # 2. pincode -> map rectangle
    restaurants = search_restaurants(pincode, area)   # 3. rectangle -> sorted restaurants
    return {
        "pincode": pincode,
        "address": area["address"],
        "exact_match": area["exact_match"],
        "bounds": {k: area[k] for k in ("south", "north", "west", "east")},
        "count": len(restaurants),
        "restaurants": restaurants,
    }