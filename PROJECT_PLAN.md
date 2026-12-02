# Letterboxd Watchlist Finder: Project Plan

Turning the `letterboxd_checker` command-line tool into a web app that can be installed on an iPhone (as a PWA) and shown on my portfolio.

> **Status:** in progress. Stages 0–2 done (shared checker + API, deployed to Render; Letterboxd doesn't block it). Stage 3 done (frontend works in iPhone Safari). Stages 4 (PWA, installed on my iPhone) and 5 (hardening, cache in Upstash Redis) done. Stage 6 (portfolio) done. Remaining: merge `web-app` into `main` and point Render at `main`. The existing CLI (`python main.py`) must keep working throughout.

---

## 1. Goals

1. **Use it from my phone.** Open an app icon, enter a Letterboxd username, pick streaming services and see which watchlist films I can watch, all without opening my laptop.
2. **Portfolio piece.** A live, polished, deployed app with a clear README, screenshots and an explanation of the technical decisions.
3. **Reuse the existing Python.** The scraper, backends, service-name mapping and cache logic stay as they are. Only the interface around them changes.
4. **£0 running cost.** Free hosting tiers and free APIs only.

### Out of scope (for now)

- A native iOS app or App Store release
- User accounts or logins
- Recommendations, ratings or anything beyond "what can I watch right now"

---

## 2. Where the project is now

| File | What it does | Reused as-is? |
| --- | --- | --- |
| `scraper.py` | Scrapes a public Letterboxd watchlist (all pages) | ✅ Yes |
| `tmdb_backend.py` | Looks up streaming availability through TMDB / JustWatch data | ✅ Yes, plus poster URLs |
| `serpapi_backend.py` | Looks up availability through Google's "Available on" panel | ✅ Yes (optional on the web) |
| `services.py` | Canonical service names, title parsing, error types | ✅ Yes |
| `storage.py` | JSON watchlist snapshot and per-film cache with expiry | ⚠️ Needs a web-friendly cache (see §7) |
| `update.py` | Compares watchlists (added/removed films) | ✅ Yes |
| `main.py` | Rich terminal UI and the lookup loop | 🔁 The lookup loop moves to a shared module |
| `config.py` | User settings and API keys from environment variables | 🔁 Settings become request parameters |
| `tests/` | Filtering, parsing, state and run tests (no network calls) | ✅ Kept and extended |

The code is already modular, so the main job is adding a web layer, not rewriting anything.

---

## 3. Target architecture

```
 iPhone (Safari / Home Screen PWA)          Laptop browser
                 │                                 │
                 └──────────────┬──────────────────┘
                                ▼
                ┌───────────────────────────────┐
                │  FastAPI app (single deploy)  │
                │                               │
                │  /            → web page      │
                │  /api/check   → JSON results  │
                │  /api/services→ service list  │
                └───────────────┬───────────────┘
                                │  uses existing modules
        ┌───────────────┬───────┴────────┬────────────────┐
        ▼               ▼                ▼                ▼
   scraper.py     tmdb_backend.py  serpapi_backend.py   cache
        │               │                │
        ▼               ▼                ▼
   letterboxd.com    TMDB API         SerpApi
```

**Key decisions**

- **A single deploy.** FastAPI serves both the static frontend and the API, so there's one host, one URL and no CORS setup.
- **TMDB is the default backend on the web.** It has no monthly cap and provides poster images. SerpApi (100 searches/month) is only enabled when I run the app myself, so public visitors can't use up its quota.
- **API keys stay on the server** as environment variables on the host, never in the frontend or in git.
- **Lookups run concurrently** so a cold run on a watchlist of about 200 films finishes in seconds rather than minutes.

---

## 4. Tech stack

| Layer | Choice | Why |
| --- | --- | --- |
| Backend | Python + FastAPI + Uvicorn | Reuses existing code and gives automatic API docs at `/docs` |
| HTTP | `requests` in a thread pool (or `httpx` async later) | Existing backends use `requests`, so a thread pool parallelises them with no rewrite |
| Frontend | Plain HTML + CSS + vanilla JS *(option: small React app)* | Easiest to host from FastAPI. React only if I want it on my CV |
| Styling | Hand-written CSS, dark "cinema" theme | Light, responsive and mobile-first |
| PWA | `manifest.webmanifest` + icons + optional service worker | Installs to the iPhone Home Screen |
| Hosting | Render (or Railway / Fly.io) free tier | Free Python web service |
| Tests | pytest (+ FastAPI `TestClient`) | Builds on the existing test suite |

---

## 5. Planned repository structure

```
letterboxd_checker/
├── main.py                 # CLI (unchanged behaviour)
├── checker.py              # NEW: shared lookup loop used by the CLI and the API
├── app.py                  # NEW: FastAPI app (API routes + static files)
├── scraper.py
├── tmdb_backend.py         # + return poster path / TMDB id
├── serpapi_backend.py
├── services.py
├── storage.py              # + in-memory / pluggable cache
├── update.py
├── config.py
├── web/                    # NEW: frontend
│   ├── index.html
│   ├── styles.css
│   ├── app.js
│   ├── manifest.webmanifest
│   ├── service-worker.js   # optional
│   └── icons/              # 180px apple-touch-icon, 192px, 512px
├── tests/
│   ├── test_api.py         # NEW
│   └── ...
├── docs/
│   └── screenshots/        # for the README and portfolio
├── requirements.txt        # + fastapi, uvicorn
├── render.yaml             # NEW: deploy config (optional)
├── README.md
└── PROJECT_PLAN.md         # this file
```

---

## 6. API design (draft)

### `GET /api/check`

| Param | Example | Notes |
| --- | --- | --- |
| `username` | `zahrang` | Required. Watchlist must be public |
| `region` | `GB` | Default `GB` |
| `services` | `Netflix,Disney Plus,BBC iPlayer` | Comma-separated canonical names |
| `refresh` | `false` | Ignore the cache |

**Response**

```json
{
  "username": "zahrang",
  "region": "GB",
  "total_films": 194,
  "checked": 192,
  "failed": ["Some Film (2021)"],
  "matches": [
    {
      "title": "Whiplash",
      "year": 2014,
      "services": ["Netflix"],
      "poster_url": "https://image.tmdb.org/t/p/w342/....jpg",
      "letterboxd_url": "https://letterboxd.com/film/whiplash-2014/"
    }
  ],
  "api_calls": 12,
  "stopped_reason": null
}
```

**Errors:** `404` user not found, `422` bad parameters, `502` Letterboxd or TMDB unreachable, `503` backend unavailable (bad key or quota).

### `GET /api/services`

Returns the list of canonical service names (from `services.py`) so the frontend can build its checkboxes.

### `GET /api/health`

Used by the host and for keeping the app awake.

*(Later, optional: stream results with Server-Sent Events so films appear as they're found.)*

---

## 7. Development stages

Each stage ends with something that works and has been committed.

### Stage 0: Setup
- [x] Create a branch `web-app`
- [x] Add `fastapi`, `uvicorn` to requirements
- [x] Confirm the existing tests pass

**Done when:** a clean branch with passing tests.

### Stage 1: Shared core + API
- [x] Move the lookup loop from `main.check_films` into `checker.py` as a function that returns data (no printing)
- [x] Make `main.py` call `checker.py` so the CLI output is unchanged
- [x] Run lookups concurrently (thread pool, bounded to respect rate limits)
- [x] Extend `tmdb_backend` to return a poster path / TMDB id alongside services (keeping the cache format compatible)
- [x] Create `app.py` with `/api/check`, `/api/services` and `/api/health`
- [x] Add `tests/test_api.py` using mocked backends (no network calls)

**Done when:** `uvicorn app:app --reload` runs locally and `/api/check?username=…` returns the correct JSON.

### Stage 2: Early deploy (risk check)
- [x] Add `render.yaml` (free web service, health check on `/api/health`, `TMDB_API_KEY` entered in the dashboard)
- [x] Deploy the API alone to Render with `TMDB_API_KEY` set as an environment variable (first deployed at `letterboxd-watchlist-finder-98m1.onrender.com`; moved to `https://watchlist-finder.onrender.com`)
- [x] **Test whether Letterboxd blocks the host's IP** (see Risks): not blocked. A cold `/api/check` on a 194-film watchlist returned 200 in ~23s, all 194 films checked, 0 failures
- [x] ~~If it's blocked, implement the fallback (CSV upload)~~: not needed

**Done when:** the deployed `/api/check` works for my username.

### Stage 3: Frontend
- [x] Mobile-first page: username input, region select, service checkboxes and a "Find films" button
- [x] Remember the username and services in `localStorage`
- [x] Loading state (progress or spinner), error messages and an empty state
- [x] Results as a poster grid: title, year and service badges, each linking to the film's Letterboxd page
- [x] Filter/sort results by service and by title
- [x] Dark, cinematic theme that's my own design (no Letterboxd logo or branding)
- [x] TMDB / JustWatch attribution in the footer
- [x] Checked in a phone-sized and a desktop browser window (Edge)
- [x] Check on a real iPhone in Safari

**Done when:** it works well on the laptop and in iPhone Safari.

### Stage 4: PWA
- [x] `manifest.webmanifest` (name, short_name, colours, `display: standalone`)
- [x] App icons, including a 180×180 `apple-touch-icon` (original ticket-stub design; source is `web/icons/icon.svg`)
- [x] iOS meta tags (`apple-mobile-web-app-capable`, status bar style)
- [x] Service worker caching the app shell (stale-while-revalidate; API calls never cached), so it opens instantly and offline
- [x] Install on my iPhone: Safari → Share → Add to Home Screen

**Done when:** it launches from the Home Screen in its own app-like window, without the Safari address bar.

### Stage 5: Hardening
- [x] Cache that works on the host: in memory, saved to a pluggable store (`storage.FileStore` locally, `storage.UpstashStore` when `UPSTASH_REDIS_REST_URL`/`_TOKEN` are set). Upstash failures are logged, never fatal
- [x] Create the free Upstash Redis database and add its two env vars on Render (done: the live app writes `watchlist-finder:cache`, ~33 KB for a 194-film watchlist)
- [x] Rate limiting per IP on `/api/check` (12 checks / 10 min, 429 + `Retry-After`; invalid requests don't count) and at most 3 checks running at once (503 "busy")
- [x] Input validation (username format, region code, known services)
- [x] Timeouts: 10s per HTTP request (already), a 60s lookup budget per check (partial results + "run again", answers so far cached), watchlists capped at 40 pages (~1,100 films, reported as `truncated`)
- [x] Logging: one line per check (films, cache hits, lookups, failures, timings), each failed lookup, rate-limit and busy refusals, cache store problems

### Stage 6: Portfolio
- [x] Screenshots in `docs/screenshots/`: iPhone search + services (real device), iPhone results and desktop search/results (demo username `cinephile_zee`, real data); metadata stripped
- [x] ~~Short screen recording or GIF of a full run~~: not needed
- [x] Update `README.md`: live demo link, screenshots, architecture diagram (Mermaid), API, deploy notes, web "Design decisions" (CLI docs kept below)
- [x] Add the project to `zahrang.github.io`: refreshed Projects card and a new project page (https://zahrang.github.io/Project3.html) linking to the live demo and the repo
- [x] ~~Write a 2–3 sentence summary for my CV and applications~~: not needed for now

---

## 8. Risks and mitigations

| Risk | Impact | Mitigation |
| --- | --- | --- |
| **Letterboxd blocks requests from cloud servers** (bot protection) | App can't read watchlists when deployed | Test in Stage 2. Fallback: users upload their Letterboxd CSV export (Settings → Import & Export) |
| **Free host sleeps when idle** | First request after a quiet spell is slow | Show a friendly "waking up…" message, and optionally a free uptime ping on `/api/health` |
| **Free host has an ephemeral disk** | `data/cache.json` is wiped on restart | In-memory cache for the session. If needed, a free hosted DB (e.g. Supabase / Turso) |
| **SerpApi quota** (100/month) | Public visitors use it up | TMDB only on the public site, with SerpApi enabled through an env flag for my own use |
| **TMDB title matching** picks the wrong film | Wrong availability | Already search with the release year. Show the poster so mismatches are obvious |
| **Slow cold runs** (~200 films) | Page seems frozen | Concurrent lookups, a progress indicator, and later streaming results |
| **Attribution / terms** | Terms-of-use problems | TMDB + JustWatch credit in the footer. No Letterboxd logo or branding |
| **API keys leaking** | Key abuse | Keys only in host environment variables, `.env` in `.gitignore` (already) |

---

## 9. Changes from the CLI design

- **Settings → request parameters.** `USERNAME`, `REGION` and `MY_SERVICES` come from the user on each request, not from `config.py`.
- **Change detection ("since last run")** assumes one user on one machine. On the web it's either dropped or stored per username (later, optional).
- **Cache.** The existing design (stores *all* services, keyed by backend + region + title, failed lookups not cached) carries over unchanged. Only where it's stored changes.

---

## 10. Possible later improvements

- Stream results as they're found (Server-Sent Events)
- Compare two users' watchlists ("what can we both watch tonight?")
- Filters by runtime, genre or year (from TMDB)
- "Leaving soon" alerts
- Share link with pre-filled username and services
