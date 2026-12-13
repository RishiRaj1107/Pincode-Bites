const $ = (id) => document.getElementById(id);
const form = $("search-form");
const pincodeInput = $("pincode");
const searchBtn = $("search-btn");
const statusEl = $("status");
const resultsEl = $("results");
const listEl = $("list");
const recentEl = $("recent");
const filterText = $("filter-text");
const filterKind = $("filter-kind");
const sortBy = $("sort-by");
const visibleCount = $("visible-count");
const showMore = $("show-more");

const RECENT_KEY = "pincode-bites-recent";
const PIN_RE = /^[1-9]\d{5}$/;
const PAGE_SIZE = 30;
const REQUEST_TIMEOUT_MS = 150000;

let payload = null;
let cacheInfo = null;
let userPos = null;
let shown = PAGE_SIZE;
let map = null;
let layer = null;
let controller = null;

/* ---------- helpers ---------- */
function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function debounce(fn, ms = 150) {
  let timer;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), ms);
  };
}

function haversineKm(lat1, lon1, lat2, lon2) {
  const rad = (d) => (d * Math.PI) / 180;
  const a =
    Math.sin(rad(lat2 - lat1) / 2) ** 2 +
    Math.cos(rad(lat1)) * Math.cos(rad(lat2)) * Math.sin(rad(lon2 - lon1) / 2) ** 2;
  return 2 * 6371 * Math.asin(Math.sqrt(a));
}

function safeHref(href, schemes) {
  return schemes.some((s) => href.toLowerCase().startsWith(s)) ? href : "";
}

function setStatus(message, kind = "info") {
  statusEl.hidden = false;
  statusEl.className = `status ${kind}`;
  if (kind === "loading") {
    statusEl.innerHTML = `<span class="spinner"></span><span>${escapeHtml(message)}</span>`;
  } else {
    statusEl.textContent = message;
  }
}

function hideStatus() {
  statusEl.hidden = true;
}

/* ---------- recent searches ---------- */
function recentPins() {
  try {
    return JSON.parse(localStorage.getItem(RECENT_KEY) || "[]").filter((p) => PIN_RE.test(p));
  } catch {
    return [];
  }
}

function saveRecent(pincode) {
  const next = [pincode, ...recentPins().filter((p) => p !== pincode)].slice(0, 6);
  localStorage.setItem(RECENT_KEY, JSON.stringify(next));
  renderRecent();
}

function renderRecent() {
  const pins = recentPins();
  recentEl.hidden = !pins.length;
  recentEl.innerHTML = pins
    .map((pin) => `<button type="button" class="chip" data-pin="${escapeHtml(pin)}">${escapeHtml(pin)}</button>`)
    .join("");
}

recentEl.addEventListener("click", (event) => {
  const pin = event.target.dataset.pin;
  if (!pin) return;
  pincodeInput.value = pin;
  form.requestSubmit();
});

/* ---------- filtering, sorting ---------- */
const cmpNum = (a, b) => (a === b ? 0 : a < b ? -1 : 1);
const cmpText = (key) => (a, b) =>
  String(a[key] || "").localeCompare(String(b[key] || ""), undefined, { sensitivity: "base" });

const comparators = {
  distance: (a, b) => cmpNum(a.distance_km ?? Infinity, b.distance_km ?? Infinity),
  me: (a, b) => cmpNum(a._me ?? Infinity, b._me ?? Infinity),
  name: cmpText("name"),
  cuisine: cmpText("cuisine"),
  kind: cmpText("kind"),
};

function visiblePlaces() {
  if (!payload) return [];
  const q = filterText.value.trim().toLowerCase();
  const kind = filterKind.value;
  return payload.restaurants
    .filter((p) => kind === "all" || p.kind === kind)
    .filter((p) => !q || [p.name, p.cuisine, p.address, p.description].join(" ").toLowerCase().includes(q))
    .sort(comparators[sortBy.value] || comparators.distance);
}

function getPosition() {
  return new Promise((resolve, reject) => {
    if (!navigator.geolocation) return reject(new Error("Geolocation is not supported."));
    navigator.geolocation.getCurrentPosition(
      (pos) => resolve({ lat: pos.coords.latitude, lon: pos.coords.longitude }),
      reject,
      { timeout: 8000 }
    );
  });
}

function applyUserPos() {
  payload.restaurants.forEach((p) => {
    p._me = haversineKm(userPos.lat, userPos.lon, p.lat, p.lon);
  });
}

/* ---------- rendering ---------- */
function tag(text, extra = "") {
  return text ? `<span class="tag ${extra}">${escapeHtml(text)}</span>` : "";
}

function line(label, value, href) {
  if (!value) return "";
  const text = escapeHtml(value);
  const inner = href
    ? `<a href="${escapeHtml(href)}" target="_blank" rel="noreferrer">${text}</a>`
    : text;
  return `<div><strong>${label}:</strong> ${inner}</div>`;
}

function statsHtml(places) {
  const cuisines = new Set(
    places.flatMap((p) => (p.cuisine || "").split(",").map((c) => c.trim()).filter(Boolean))
  );
  return [
    ["Places", places.length],
    ["Restaurants", places.filter((p) => p.kind === "restaurant").length],
    ["Fast food", places.filter((p) => p.kind === "fast food").length],
    ["With phone", places.filter((p) => p.phone).length],
    ["Cuisines", cuisines.size],
  ]
    .map(([label, value]) => `<div class="stat"><b>${value}</b><span>${label}</span></div>`)
    .join("");
}

function cardHtml(place, index) {
  const cuisineTags = (place.cuisine || "")
    .split(",")
    .map((c) => c.trim())
    .filter(Boolean)
    .map((c) => tag(c))
    .join("");
  const phone = place.phone ? safeHref(`tel:${place.phone.replace(/\s+/g, "")}`, ["tel:"]) : "";
  const email = place.email ? safeHref(`mailto:${place.email}`, ["mailto:"]) : "";
  const site = place.website ? safeHref(place.website, ["http://", "https://"]) : "";
  const coords =
    Number.isFinite(place.lat) && Number.isFinite(place.lon)
      ? `${place.lat.toFixed(5)}, ${place.lon.toFixed(5)}`
      : "";
  const away = [
    place.distance_km != null ? `${place.distance_km} km from area center` : "",
    place._me != null ? `${place._me.toFixed(1)} km from you` : "",
  ]
    .filter(Boolean)
    .join(" · ");
  return `
    <li class="card">
      <h3>${index}. ${escapeHtml(place.name)}</h3>
      <div class="tags">${tag(place.kind, "kind")}${cuisineTags}</div>
      <div class="details">
        ${line("About", place.description)}
        ${line("Address", place.address || "Not listed on the map")}
        ${line("Phone", place.phone, phone)}
        ${line("Email", place.email, email)}
        ${line("Website", place.website, site)}
        ${line("Distance", away)}
        ${line("Coordinates", coords)}
      </div>
      <div class="links">
        <a href="${escapeHtml(place.osm_url || "")}" target="_blank" rel="noreferrer">OpenStreetMap page</a>
        <a href="${escapeHtml(place.maps_url || "")}" target="_blank" rel="noreferrer">View on Google Maps</a>
      </div>
    </li>`;
}

let fitTarget = null; // the area the map should show

function fitMap() {
  if (!map || !fitTarget) return;
  map.invalidateSize();
  map.fitBounds(fitTarget, { maxZoom: 16 });
}

function ensureMap() {
  if (map) return map;
  map = L.map("map", { scrollWheelZoom: false });
  L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: "&copy; OpenStreetMap",
  }).addTo(map);
  // A map cannot be fitted while its box is hidden or still being laid out.
  // Re-fit whenever the box changes size, so it always ends up zoomed to the area.
  new ResizeObserver(fitMap).observe($("map"));
  return map;
}

function renderMap(places) {
  const leafletMap = ensureMap();
  if (layer) layer.remove();
  layer = L.markerClusterGroup ? L.markerClusterGroup() : L.layerGroup();
  places.forEach((p) =>
    layer.addLayer(
      L.marker([p.lat, p.lon]).bindPopup(
        `<strong>${escapeHtml(p.name)}</strong><br>${escapeHtml(p.kind)}${p.cuisine ? " · " + escapeHtml(p.cuisine) : ""}`
      )
    )
  );
  layer.addTo(leafletMap);

  const b = payload.bounds;
  fitTarget = places.length
    ? L.latLngBounds(places.map((p) => [p.lat, p.lon])).pad(0.18)
    : L.latLngBounds([[b.south, b.west], [b.north, b.east]]);
  fitMap();
}

function cacheNote() {
  if (!cacheInfo) return "";
  if (cacheInfo.state === "STALE") return " · older saved results (map service unavailable)";
  if (cacheInfo.state === "HIT") {
    const mins = Math.floor(cacheInfo.age / 60);
    return mins < 1 ? " · cached just now" : ` · cached ${mins} min ago`;
  }
  return " · fresh from OpenStreetMap";
}

function renderList(places) {
  listEl.innerHTML = places.slice(0, shown).map((p, i) => cardHtml(p, i + 1)).join("");
  const left = places.length - shown;
  showMore.hidden = left <= 0;
  showMore.textContent = `Show more (${left} left)`;
  visibleCount.textContent =
    `Showing ${Math.min(shown, places.length)} of ${places.length}` + cacheNote();
}

function render({ full = true } = {}) {
  if (!payload) return;
  resultsEl.hidden = false; // show first: Leaflet cannot measure a hidden map
  const places = visiblePlaces();
  if (full) {
    $("place-title").textContent = `${payload.count} places near ${payload.pincode}`;
    $("place-meta").textContent = payload.address;
    const warn = $("place-warn");
    warn.hidden = payload.exact_match !== false;
    warn.textContent = "No exact postcode match was found on the map, so this is the closest guess and may include a nearby area.";
    $("stats").innerHTML = statsHtml(payload.restaurants);
    $("dl-csv").href = `/api/export?pincode=${payload.pincode}&format=csv`;
    $("dl-json").href = `/api/export?pincode=${payload.pincode}&format=json`;
    renderMap(places);
  }
  renderList(places);
}

/* ---------- search ---------- */
async function search(pincode) {
  if (controller) controller.abort();
  const current = (controller = new AbortController());
  const timer = setTimeout(() => current.abort(), REQUEST_TIMEOUT_MS);

  resultsEl.hidden = true;
  searchBtn.disabled = true;
  setStatus("Searching the map for this pincode. This can take up to about 40 seconds.", "loading");
  try {
    const response = await fetch(`/api/search?pincode=${encodeURIComponent(pincode)}`, { signal: current.signal });
    let data = {};
    try {
      data = await response.json();
    } catch {
      /* non-JSON error body */
    }
    if (!response.ok) throw new Error(data.error || `Search failed (${response.status}).`);
    payload = data;
    cacheInfo = { state: response.headers.get("X-Cache"), age: Number(response.headers.get("Age") || 0) };
    if (userPos) applyUserPos();
    shown = PAGE_SIZE;
    saveRecent(pincode);
    hideStatus();
    if (!data.restaurants.length) setStatus("No restaurants are mapped for this pincode yet. Try a nearby city pincode.");
    render();
  } catch (error) {
    if (error.name === "AbortError") {
      if (current === controller) setStatus("Search timed out. Please try again.", "error");
    } else {
      setStatus(error.message, "error");
    }
  } finally {
    clearTimeout(timer);
    if (current === controller) searchBtn.disabled = false;
  }
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  const pincode = pincodeInput.value.trim();
  if (!PIN_RE.test(pincode)) {
    setStatus("Enter a valid 6-digit Indian pincode (it cannot start with 0).", "error");
    return;
  }
  const url = new URL(window.location.href);
  url.searchParams.set("pincode", pincode);
  history.replaceState({}, "", url);
  search(pincode);
});

const refilter = debounce(() => {
  shown = PAGE_SIZE;
  render({ full: true });
});
filterText.addEventListener("input", refilter);
filterKind.addEventListener("change", refilter);

sortBy.addEventListener("change", async () => {
  if (sortBy.value === "me" && !userPos && payload) {
    try {
      userPos = await getPosition();
      applyUserPos();
    } catch {
      sortBy.value = "distance";
      setStatus("Could not get your location. Allow location access to sort by distance from you.", "error");
      setTimeout(hideStatus, 4000);
    }
  }
  shown = PAGE_SIZE;
  render({ full: false });
});

showMore.addEventListener("click", () => {
  shown += PAGE_SIZE;
  render({ full: false });
});

renderRecent();
const starter = new URLSearchParams(window.location.search).get("pincode");
if (starter && PIN_RE.test(starter)) {
  pincodeInput.value = starter;
  form.requestSubmit();
}
