# Pincode Bites

Type an Indian pincode, get the restaurants and fast-food places mapped in that area.
Filter, sort, see them on a map, and download CSV or JSON. Uses OpenStreetMap only: no API key, no billing.
Python standard library on the back end, plain HTML/JS on the front end.

## Run

```bash
python app.py                      # opens http://127.0.0.1:8765
pip install -r requirements-dev.txt && python -m pytest    # tests
docker build -t pincode-bites . && docker run -p 8765:8765 -e PB_CONTACT=you@example.com pincode-bites
```

Set `PB_CONTACT` to your email. The Nominatim usage policy asks for an identifying User-Agent.

## How it works

```
Browser ──GET /api/search?pincode=412307──► app.py
                                              │ validate  ^[1-9][0-9]{5}$
                                              ▼
                                   RESULT_CACHE (TTL, single-flight, stale-if-error)
                                     hit ─────────────────────────────► JSON
                                     miss
                                              ▼
                      GEO_CACHE ─► Nominatim: pincode -> candidate places (limit 5)
                                   pick exact postcode match, else first guess
                                   bounding box -> resize/pad to a sane search rectangle
                                              ▼
                                   Overpass: nwr[amenity~restaurant|fast_food](bbox)
                                   retries x3, mirror per attempt, backoff, "remark" check
                                              ▼
                      normalise tags -> drop other-postcode places -> de-duplicate (50 m)
                      -> distance from area centre -> sort -> JSON (+ X-Cache, Age headers)
```

## Files

| File | Purpose |
|---|---|
| `app.py` | HTTP server, routes, CSV/JSON export, rate limit, caching wiring |
| `restaurants_by_pincode.py` | Geocoding, Overpass query, retries, normalising, de-duplication |
| `infra.py` | `TTLCache` (single-flight, stale-if-error), `Throttle`, `RateLimiter` |
| `config.py` | All settings in one place |
| `static/` | `index.html`, `app.js`, `styles.css` |
| `tests/` | pytest suite (offline, network is mocked) |

## Endpoints

- `GET /api/search?pincode=412307` returns JSON. Headers: `X-Cache: HIT|MISS|STALE`, `Age`.
- `GET /api/export?pincode=412307&format=csv|json` downloads the file.
- `GET /health` returns cache statistics.

## Configuration

All settings are plain constants in `config.py` (area size, cache times, retries, mirrors, rate limit).
`PB_HOST`, `PB_PORT`, `PB_OPEN_BROWSER` and `PB_CONTACT` can also be set as environment variables. Set `PB_CONTACT` to your email.

## Design decisions and trade-offs

- **Standard library only.** Nothing to install, easy to read. For many users I would move to FastAPI and Redis.
- **OpenStreetMap, not Google.** Free and key-less, but the data is volunteer-mapped. Quiet areas can come back short and there are **no ratings** in OSM.
- **A pincode is a postal zone, not a polygon.** The app searches a rectangle, so results can include neighbouring pincodes. Most OSM places carry no postcode tag, so they cannot be filtered out. Results are sorted by distance from the area centre.
- **Resilience.** Per-pincode single-flight, a cap on simultaneous upstream calls, a 1.1 s gap between Nominatim calls, retries with mirror fallback, short caching of empty results, stale-if-error, and a per-IP rate limit.
- **Security.** Pincode is validated before use, and the Overpass query only contains numbers. CSV cells that start with `= + - @` are quoted to stop spreadsheet formula injection. All HTML is escaped, and links are limited to `http(s)`, `tel:` and `mailto:`.

## Known limits

- The cache is in memory and per process. A restart clears it, and several processes would not share it.
- Only restaurants and fast-food places are searched, and only what is mapped.
- If Nominatim has no postcode match, the first guess is used and the UI shows a warning.

## Scaling story

Redis for a shared cache, a job queue for slow searches, a self-hosted Overpass instance, and a pincode boundary dataset with point-in-polygon filtering instead of a rectangle.
