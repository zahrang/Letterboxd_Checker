"use strict";

// Talks to the FastAPI backend in app.py (same origin, so no CORS).
const STORAGE_KEY = "watchlist-finder:v1";
const SERVICES_KEY = "watchlist-finder:services"; // last service list from the API, for offline launches
const REQUEST_TIMEOUT_MS = 180_000; // a cold start plus a cold ~200-film run fits well inside this

const $ = (id) => document.getElementById(id);
const form = $("search");
const usernameInput = $("username");
const regionSelect = $("region");
const servicesBox = $("services");
const toggleAll = $("toggle-all");
const formError = $("form-error");
const submitButton = $("submit");
const statusBox = $("status");
const results = $("results");
const grid = $("grid");

const view = { data: null, service: "", query: "", sort: "watchlist" };

// Shorter names for display. The API still gets the canonical names from services.py.
const DISPLAY_NAMES = {
  "Amazon Prime Video": "Prime Video",
  "Apple TV Plus": "Apple TV+",
  "Disney Plus": "Disney+",
  "Paramount Plus": "Paramount+",
};
const displayName = (service) => DISPLAY_NAMES[service] || service;

// Colour blocks for films with no poster: [background, text].
const FALLBACK_COLOURS = [
  ["#1f4e5a", "#f6dfb0"], ["#e8dcc3", "#2a1d18"], ["#3d5a3b", "#f6dfb0"],
  ["#b84630", "#f9e3c2"], ["#2f2a4f", "#f6dfb0"], ["#f0b9a8", "#2a1d18"],
];

// ---------- Small DOM helper (textContent only, so API data is never parsed as HTML) ----------
function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children) {
    if (child !== null && child !== undefined) node.append(child);
  }
  return node;
}

function checkIcon() {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("class", "check");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
  path.setAttribute("d", "M5 12.5l4.5 4.5L19 7.5");
  svg.append(path);
  return svg;
}

// ---------- Saved settings ----------
function loadSettings() {
  try {
    return JSON.parse(localStorage.getItem(STORAGE_KEY)) || {};
  } catch {
    return {};
  }
}

function saveSettings(settings) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(settings));
  } catch {
    // Private browsing or storage full: the app still works, it just won't remember.
  }
}

// ---------- Form ----------
function selectedServices() {
  return [...servicesBox.querySelectorAll("input:checked")].map((input) => input.value);
}

function updateToggleAll() {
  const boxes = servicesBox.querySelectorAll("input");
  const allOn = boxes.length > 0 && [...boxes].every((input) => input.checked);
  toggleAll.textContent = allOn ? "Clear" : "Select all";
  const count = selectedServices().length;
  $("selected-count").replaceChildren(
    ...(count ? [` · ${count} `, el("span", { class: "long", text: "selected" })] : []),
  );
}

function renderServiceChoices(names, chosen) {
  servicesBox.replaceChildren(
    ...names.map((name) =>
      el("label", { class: "chip" },
        el("input", { type: "checkbox", name: "services", value: name, checked: chosen.has(name) }),
        el("span", {}, checkIcon(), displayName(name)),
      ),
    ),
  );
  updateToggleAll();
}

/** Accepts "name", "@name" or a pasted Letterboxd URL such as letterboxd.com/name/watchlist/. */
function cleanUsername(raw) {
  let value = raw.trim().replace(/^@/, "");
  const fromUrl = value.match(/letterboxd\.com\/([^/?#]+)/i);
  if (fromUrl) value = fromUrl[1];
  return value;
}

function showFormError(message) {
  formError.textContent = message;
  formError.hidden = !message;
}

async function init() {
  const saved = loadSettings();
  if (saved.username) usernameInput.value = saved.username;
  if (saved.region) regionSelect.value = saved.region;

  let names = [];
  try {
    const response = await fetch("/api/services");
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    names = (await response.json()).services;
    try { localStorage.setItem(SERVICES_KEY, JSON.stringify(names)); } catch { /* not essential */ }
  } catch {
    // Offline or the server is down: fall back to the list from the last visit.
    try { names = JSON.parse(localStorage.getItem(SERVICES_KEY)) || []; } catch { names = []; }
    if (names.length === 0) {
      showFormError("Couldn't load the list of services. Refresh the page to try again.");
      return;
    }
  }
  renderServiceChoices(names, new Set(saved.services || []));
}

servicesBox.addEventListener("change", updateToggleAll);

toggleAll.addEventListener("click", () => {
  const boxes = [...servicesBox.querySelectorAll("input")];
  const turnOn = !boxes.every((input) => input.checked);
  boxes.forEach((input) => { input.checked = turnOn; });
  updateToggleAll();
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const username = cleanUsername(usernameInput.value);
  usernameInput.value = username;
  const region = regionSelect.value;
  const services = selectedServices();

  if (!username) return showFormError("Enter your Letterboxd username.");
  if (!/^[A-Za-z0-9_]{1,40}$/.test(username)) {
    return showFormError("Usernames only contain letters, numbers and underscores.");
  }
  if (services.length === 0) return showFormError("Pick at least one streaming service.");
  showFormError("");

  saveSettings({ username, region, services });
  await runCheck({ username, region, services });
});

// ---------- Talking to the API ----------
async function runCheck({ username, region, services }) {
  const params = new URLSearchParams({ username, region, services: services.join(",") });
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  const stopLoading = showLoading(username);
  submitButton.disabled = true;
  results.hidden = true;
  reveal(statusBox);

  try {
    const response = await fetch(`/api/check?${params}`, { signal: controller.signal });
    const body = await response.json().catch(() => null);
    if (!response.ok) {
      showError(errorTitle(response.status), errorMessage(response.status, body, username));
      return;
    }
    showResults(body, services, regionSelect.selectedOptions[0].textContent);
    reveal(results.hidden ? statusBox : results);
  } catch (error) {
    if (error.name === "AbortError") {
      showError("That took too long", "The server didn't answer in time. Try again in a minute.");
    } else {
      showError("Couldn't reach the server", "Check your connection and try again.");
    }
  } finally {
    clearTimeout(timeout);
    stopLoading();
    submitButton.disabled = false;
  }
}

function errorTitle(status) {
  if (status === 404) return "User not found";
  if (status === 422) return "Check your details";
  if (status === 429) return "Slow down a little";
  return "Something went wrong";
}

function errorMessage(status, body, username) {
  if (status === 404) {
    return `There's no Letterboxd user called "${username}". Check the spelling, and make sure the watchlist is public.`;
  }
  const detail = body && body.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail) && detail[0] && detail[0].msg) return detail[0].msg;
  if (status === 502) return "Letterboxd or TMDB didn't respond. Try again in a minute.";
  if (status === 503) return "The availability service isn't available right now. Try again later.";
  return `The server returned an error (HTTP ${status}).`;
}

// ---------- Status area ----------
/** On a phone the status and results sit below the form, off-screen: scroll them into view. */
function reveal(node) {
  const smooth = !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  node.scrollIntoView({ behavior: smooth ? "smooth" : "auto", block: "start" });
}

function setStatus(kind, ...children) {
  statusBox.className = `status ${kind}`;
  statusBox.replaceChildren(...children);
  statusBox.hidden = children.length === 0;
}

function showLoading(username) {
  const stage = el("p");
  const elapsed = el("p", { class: "elapsed" });
  setStatus("loading", el("div", { class: "reel", "aria-hidden": "true" }),
    el("h2", { text: `Checking ${username}'s watchlist` }), stage, elapsed);

  const started = Date.now();
  const tick = () => {
    const seconds = Math.floor((Date.now() - started) / 1000);
    stage.textContent =
      seconds < 6 ? "Reading the watchlist from Letterboxd…"
        : seconds < 25 ? "Looking up where each film is streaming…"
          : "Still going. If the server was asleep, the first run can take about a minute.";
    elapsed.textContent = `${seconds}s`;
  };
  tick();
  const timer = setInterval(tick, 1000);
  return () => clearInterval(timer);
}

function showError(title, message) {
  setStatus("error", el("h2", { text: title }), el("p", { text: message }));
}

// ---------- Results ----------
function showResults(data, services, regionName) {
  view.data = { ...data, matches: data.matches.map((film, index) => ({ ...film, index })) };
  view.service = "";
  view.query = "";
  $("query").value = "";

  if (data.matches.length === 0) {
    setStatus("empty",
      el("h2", { text: "Nothing to stream right now" }),
      el("p", {
        text: `None of the ${data.total_films} films on ${data.username}'s watchlist are on `
          + `${listJoin(services.map(displayName))} in ${regionName}.`,
      }),
      notesFor(data) ? el("p", { text: notesFor(data) }) : null,
    );
    return;
  }

  setStatus("");
  const count = data.matches.length;
  $("summary").textContent = `${count} ${count === 1 ? "film" : "films"} you can stream tonight`;
  $("region-label").textContent = regionName;
  $("from").textContent = `from @${data.username}'s watchlist`;
  $("notes").textContent = [
    `Checked ${data.checked} of ${data.total_films} films.`,
    notesFor(data),
  ].filter(Boolean).join(" ");

  renderFilters();
  renderGrid();
  results.hidden = false;
}

function notesFor(data) {
  const notes = [];
  if (data.truncated) notes.push(`Only the first ${data.total_films} films were checked: that's a very long watchlist.`);
  const failed = data.failed.length;
  if (failed) notes.push(`${failed} ${failed === 1 ? "film" : "films"} couldn't be checked.`);
  if (data.stopped_reason) notes.push(data.stopped_reason);
  return notes.join(" ");
}

function listJoin(items) {
  if (items.length <= 2) return items.join(" or ");
  return `${items.slice(0, -1).join(", ")} or ${items.at(-1)}`;
}

function renderFilters() {
  const counts = new Map();
  for (const film of view.data.matches) {
    for (const service of film.services) counts.set(service, (counts.get(service) || 0) + 1);
  }
  const filters = $("filters");
  if (counts.size < 2) {
    filters.replaceChildren();
    return;
  }
  const option = (value, label, count) =>
    el("label", { class: "chip" },
      el("input", { type: "radio", name: "filter", value, checked: view.service === value }),
      el("span", {}, label, el("span", { class: "count", text: String(count) })),
    );
  const byCount = [...counts].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  filters.replaceChildren(
    option("", "All", view.data.matches.length),
    ...byCount.map(([service, count]) => option(service, displayName(service), count)),
  );
}

function visibleFilms() {
  const query = view.query.trim().toLowerCase();
  const films = view.data.matches.filter((film) =>
    (!view.service || film.services.includes(view.service))
    && (!query || film.title.toLowerCase().includes(query)));

  const year = (film) => film.year ?? 0;
  const sorters = {
    watchlist: (a, b) => a.index - b.index,
    title: (a, b) => a.title.localeCompare(b.title, undefined, { sensitivity: "base" }),
    newest: (a, b) => year(b) - year(a) || a.index - b.index,
    oldest: (a, b) => year(a) - year(b) || a.index - b.index,
  };
  return films.sort(sorters[view.sort]);
}

function fallbackPoster(title, year) {
  let hash = 0;
  for (const char of title) hash = (hash * 31 + char.codePointAt(0)) >>> 0;
  const [bg, ink] = FALLBACK_COLOURS[hash % FALLBACK_COLOURS.length];
  const block = el("div", { class: "fallback", style: `--fb-bg:${bg};--fb-ink:${ink}` },
    el("span", { class: "fb-year", text: year ? String(year) : "" }),
    el("span", { class: "fb-title", text: title }));
  return block;
}

function filmCard(film) {
  const label = film.year ? `${film.title} (${film.year})` : film.title;
  const poster = el("div", { class: "poster" },
    film.poster_url
      ? el("img", {
        src: film.poster_url, alt: `Poster for ${label}`, loading: "lazy", decoding: "async",
        "data-title": film.title, "data-year": film.year ?? "",
      })
      : fallbackPoster(film.title, film.year));
  const info = el("div", { class: "info" },
    el("h3", {}, film.title, film.year ? el("span", { class: "year-inline", text: ` (${film.year})` }) : null),
    film.year ? el("p", { class: "year-line", text: String(film.year) }) : null,
    el("div", { class: "badges" }, ...film.services.map((s) => el("span", { class: "badge", text: displayName(s) }))),
  );
  const inner = film.letterboxd_url
    ? el("a", { href: film.letterboxd_url, target: "_blank", rel: "noopener", title: `${label} on Letterboxd` }, poster, info)
    : el("div", {}, poster, info);
  return el("li", { class: "card" }, inner);
}

function renderGrid() {
  const films = visibleFilms();
  grid.replaceChildren(...films.map(filmCard));
  $("no-filter-match").hidden = films.length > 0;
}

// A poster that fails to load is swapped for the title-card fallback.
grid.addEventListener("error", (event) => {
  const img = event.target;
  if (img.tagName !== "IMG") return;
  img.replaceWith(fallbackPoster(img.dataset.title, img.dataset.year));
}, true);

$("filters").addEventListener("change", (event) => {
  view.service = event.target.value;
  renderGrid();
});
$("query").addEventListener("input", (event) => {
  view.query = event.target.value;
  renderGrid();
});
$("sort").addEventListener("change", (event) => {
  view.sort = event.target.value;
  renderGrid();
});

init();

// Offline-capable app shell (see service-worker.js). Not essential, so failures are ignored.
if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/service-worker.js").catch(() => {});
  });
}
