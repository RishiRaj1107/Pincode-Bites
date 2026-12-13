# Pincode Bites

Type an Indian pincode to discover restaurants and fast-food places mapped in that area.

Filter and sort results, view restaurant locations on an interactive map, and download search results in **CSV or JSON format**.

Built using OpenStreetMap, Python's standard library for the backend, and plain HTML/CSS/JavaScript for the frontend. No API keys or paid services required.

## Run

```bash
python app.py
# Opens http://127.0.0.1:8765

pip install -r requirements-dev.txt && python -m pytest
# Run tests
```

Set `PB_CONTACT` to your email. The Nominatim usage policy requires an identifying User-Agent.

## How it works

```text
Browser
   |
   | GET /api/search?pincode=560035
   v
app.py
   |
   | Validate pincode: ^[1-9][0-9]{5}$
   v
RESULT_CACHE
   |
   | Cache hit --------------------> Return JSON
   |
   | Cache miss
   v
GEO_CACHE
   |
   v
Nominatim
   | Find pincode location (up to 5 candidates)
   | Prefer exact postcode match, otherwise use first guess
   | Get bounding box and resize/pad search rectangle
   v
Overpass API
   | Search restaurants and fast-food places
   | Retry up to 3 times with mirror fallback and backoff
   v
Normalize tags
   |
   v
Filter other-postcode places
   |
   v
Remove duplicates (50 m)
   |
   v
Calculate distance from area centre
   |
   v
Sort results and return JSON
   |
   v
Browser displays results on map
```

## Files

| File | Purpose |
|---|---|
| `app.py` | HTTP server, routes, CSV/JSON export, rate limiting and caching |
| `restaurants_by_pincode.py` | Geocoding, Overpass queries, retries, normalization and deduplication |
| `infra.py` | TTLCache (single-flight, stale-if-error), Throttle and RateLimiter |
| `config.py` | Centralized application settings |
| `static/` | Frontend HTML, JavaScript and CSS |
| `tests/` | Offline pytest suite with mocked network requests |

## Endpoints

- `GET /api/search?pincode=560035` – Returns restaurant search results in JSON.
- `GET /api/export?pincode=560035&format=csv` – Downloads search results as a CSV file.
- `GET /api/export?pincode=560035&format=json` – Downloads search results as a JSON file.
- `GET /health` – Returns cache statistics.

Search responses include `X-Cache: HIT|MISS|STALE` and `Age` headers.

## Export Results

Users can download their restaurant search results in two formats:

- **CSV:** Useful for Excel, Google Sheets and further data analysis.
- **JSON:** Useful for developers, integrations and programmatic data processing.

Both formats are generated using the same restaurant search results.

## Configuration

All settings are defined as constants in `config.py`, including area size, cache durations, retry settings, API mirrors and rate limits.

The following environment variables are also supported:

- `PB_HOST`
- `PB_PORT`
- `PB_OPEN_BROWSER`
- `PB_CONTACT`

Set `PB_CONTACT` to your email address to identify your application when making Nominatim requests.

## Design Decisions and Trade-offs

- **Standard library only:** No additional backend framework is required. For a larger application, I would consider FastAPI and Redis.
- **OpenStreetMap instead of Google Maps:** Free and does not require an API key, but its data depends on volunteer contributions. Some areas may have incomplete listings, and OSM does not provide restaurant ratings.
- **Pincode search limitations:** A pincode represents a postal zone, not necessarily a rectangular geographical area. The application searches a bounding rectangle, so results may include neighbouring pincodes. Most OSM places do not have postcode tags, making complete postcode filtering impossible. Results are sorted by distance from the area centre.
- **Resilience:** Per-pincode single-flight caching, limits on simultaneous upstream calls, a 1.1-second gap between Nominatim requests, retries with mirror fallback, caching of empty results, stale-if-error support and per-IP rate limiting.
- **Security:** Pincodes are validated before use, and Overpass queries contain only numeric coordinates. CSV cells beginning with `=`, `+`, `-` or `@` are protected against spreadsheet formula injection. HTML is escaped, and links are restricted to `http(s)`, `tel:` and `mailto:`.

## Known Limitations

- Cache is in-memory and per process. Restarting the application clears it, and multiple processes do not share cached data.
- Only restaurants and fast-food places are searched, and results depend on what is mapped in OpenStreetMap.
- If Nominatim cannot find an exact postcode match, the first available candidate is used and the UI displays a warning.
- Search results may include places from neighbouring pincodes because the application uses a rectangular bounding box.

## Possible Future Improvements

- Redis for shared caching across multiple application instances.
- A job queue for handling slow searches asynchronously.
- A self-hosted Overpass instance for better control over API availability.
- A pincode boundary dataset with point-in-polygon filtering instead of rectangular bounding-box searches.

## Data and Attribution

Map data © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors. Geocoding is provided by Nominatim, and place data is retrieved through the Overpass API. Please follow their respective usage policies.


## Additional Application View

![Pincode Bites search results with map](Images/Search.png)


![Pincode Bites additional search view](Images/Search1.png)


![Downloaded in CSV Format](Images/Csv.png)