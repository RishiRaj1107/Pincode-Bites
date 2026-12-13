<h1 align="center">Pincode Bites</h1>

<p align="center">
  Type an Indian pincode and discover the restaurants and fast-food places mapped in that area.<br>
  Filter, sort, explore them on a map, and download the results as CSV or JSON.
</p>

<p align="center">
  <img src="Images/Search.png" alt="Pincode Bites search results with an interactive map" width="900">
</p>

Built with OpenStreetMap data, the Python standard library on the back end, and plain HTML, CSS and JavaScript on the front end. No API keys or paid services required.

## Features

- Search by any 6-digit Indian pincode
- Interactive map with clustered markers (Leaflet)
- Filter by name, cuisine or address, and by type (restaurant or fast food)
- Sort by distance, name, cuisine or type
- Download results as CSV or JSON
- Caching, per-IP rate limiting, and retries with mirror fallback
- CSV formula-injection protection and strict input validation

## Screenshots

<p align="center">
  <img src="Images/Search1.png" alt="Restaurant list with filters and sorting" width="48%">
  <img src="Images/Csv.png" alt="Search results downloaded as a CSV file" width="48%">
</p>

## Quick start

Requires Python 3.10 or newer.

```bash
git clone https://github.com/<your-username>/<your-repo>.git
cd <your-repo>
PB_CONTACT=you@example.com python app.py
```

Then open http://127.0.0.1:8765. On Windows PowerShell, run `$env:PB_CONTACT = "you@example.com"` first.

The Nominatim usage policy requires an identifying User-Agent, so set `PB_CONTACT` to your email address.

To run the tests:

```bash
pip install -r requirements-dev.txt
python -m pytest
```

## How it works

```text
Browser -- GET /api/search?pincode=560035 --> app.py
   validate pincode (^[1-9][0-9]{5}$)
   -> result cache: hit returns JSON immediately
   -> Nominatim: pincode to area (exact postcode match preferred)
   -> Overpass: restaurants and fast food in the area (3 tries, mirror fallback, backoff)
   -> clean tags, drop other-postcode places, remove duplicates within 50 m
   -> distance from area centre, sort, return JSON
Browser shows the list and the map
```

| File | Purpose |
|---|---|
| `app.py` | HTTP server, routes, CSV/JSON export, rate limiting, caching |
| `restaurants_by_pincode.py` | Geocoding, Overpass queries, retries, cleaning, de-duplication |
| `infra.py` | `TTLCache` (single-flight, stale-if-error), `Throttle`, `RateLimiter` |
| `config.py` | Settings, each overridable with a `PB_*` environment variable |
| `static/` | Front end: HTML, JavaScript and CSS |
| `tests/` | Offline pytest suite with mocked network requests |

## API

| Endpoint | Description |
|---|---|
| `GET /api/search?pincode=560035` | Restaurant list as JSON |
| `GET /api/export?pincode=560035&format=csv` | Download as CSV (or `format=json`) |
| `GET /health` | Uptime and cache statistics |

Search responses include `X-Cache: HIT|MISS|STALE` and `Age` headers.

## Configuration

Every setting in `config.py` can be overridden with a `PB_` environment variable. The most useful ones:

| Variable | Default | Meaning |
|---|---|---|
| `PB_HOST` / `PB_PORT` | `127.0.0.1` / `8765` | Bind address and port |
| `PB_OPEN_BROWSER` | `true` | Open the browser on start |
| `PB_CONTACT` | placeholder | Your email, for the Nominatim User-Agent |
| `PB_RESULT_TTL` | `3600` | Seconds to cache results |
| `PB_RATE_LIMIT` / `PB_RATE_WINDOW` | `30` / `60` | Requests per window, per IP |

## Design decisions

- **Standard library only.** Nothing to install, and easy to read. For a larger app I would consider FastAPI and Redis.
- **OpenStreetMap, not Google Maps.** Free and key-less, but volunteer-mapped, so quiet areas can have few results and there are no ratings.
- **A pincode is a postal zone, not a rectangle.** The app searches a bounding box, so results can include neighbouring pincodes. Results are sorted by distance from the area centre.
- **Resilience.** Single-flight loading, a cap on simultaneous upstream calls, a 1.1 s gap between Nominatim requests, retries, stale-if-error and per-IP rate limiting.

## Known limitations

- The cache is in memory and per process, so a restart clears it.
- Only restaurants and fast-food places are searched, and only what is mapped.
- If there is no exact postcode match, the first candidate is used and the page shows a warning.

## Future improvements

- Redis for a shared cache
- A job queue for slow searches
- A self-hosted Overpass instance
- Pincode boundary polygons instead of a rectangle

## Data and attribution

Map data (c) [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors. Geocoding by Nominatim and place data from the Overpass API. Please follow their usage policies.