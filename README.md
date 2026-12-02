# Watchlist Finder

**Which films on your Letterboxd watchlist can you stream tonight?**

Enter a public Letterboxd username and pick the services you pay for. Watchlist Finder checks every film and shows the ones included with your subscriptions, leaving out rentals, purchases and paid add-on channels. It works in any browser and installs on an iPhone like an app. The same code also runs as a command-line tool.

**Live demo: [watchlist-finder.onrender.com](https://watchlist-finder.onrender.com)**
<sub>(Free hosting: the first visit after a quiet spell can take up to a minute while the server wakes up.)</sub>

[![tests](https://github.com/zahrang/Letterboxd_Checker/actions/workflows/tests.yml/badge.svg)](https://github.com/zahrang/Letterboxd_Checker/actions/workflows/tests.yml)

<table>
  <tr>
    <td align="center"><img src="docs/screenshots/iphone-search.jpg" width="250" alt="iPhone: the search page with username, region and service choices"></td>
    <td align="center"><img src="docs/screenshots/iphone-services.jpg" width="250" alt="iPhone: streaming service toggles and the Find films button"></td>
    <td align="center"><img src="docs/screenshots/iphone-results.jpg" width="250" alt="iPhone: results list with posters, years and service badges"></td>
  </tr>
  <tr>
    <td align="center"><sub>Search (iPhone, Safari)</sub></td>
    <td align="center"><sub>Choosing services</sub></td>
    <td align="center"><sub>Results</sub></td>
  </tr>
</table>

![Desktop: a grid of film posters with the services each is on](docs/screenshots/desktop-results.jpg)

## Features

- **Fast**: a 200-film watchlist is checked concurrently in about 15–25 seconds the first time, and in a few seconds after that, thanks to a shared cache
- **Only what you can actually watch**: only listings included with a subscription (or free) count. Rentals, purchases and add-ons like "MUBI Amazon Channel" don't
- **15 services**: Netflix, Prime Video, Disney+, Apple TV+, HBO Max, Paramount+, NOW, MUBI, BFI Player, BBC iPlayer, ITVX, Channel 4, Channel 5, YouTube Premium and Tubi, in 11 regions
- **Installs like an app**: a PWA with its own icon, full-screen launch and an offline-capable app shell. Your username and services are remembered on the device
- **Results you can explore**: poster grid (desktop) or list (phone), filter by service, search titles, sort by watchlist order, title or year. Every film links to its Letterboxd page
- **Built to survive a public URL**: per-IP rate limiting, a cap on concurrent checks, a time budget per check, input validation and logging
- **Command-line version too**: change detection between runs, subscription suggestions, CSV/JSON export (see [Command-line tool](#command-line-tool))

## How it works

```mermaid
flowchart LR
    user["iPhone / browser<br/>(PWA: web/)"] -->|"GET /api/check"| api["FastAPI app<br/>app.py on Render"]
    api --> scraper["scraper.py"] --> lb[("letterboxd.com<br/>watchlist pages")]
    api --> checker["checker.py<br/>thread pool + time limit"]
    checker --> tmdb[("TMDB API<br/>JustWatch data")]
    checker <--> cache[("Cache<br/>Upstash Redis")]
    cli["CLI<br/>main.py"] --> scraper
    cli --> checker
```

1. **Read the watchlist**: `scraper.py` reads every page of the public watchlist (`letterboxd.com/<user>/watchlist/page/N/`).
2. **Reuse what's known**: each film's result is cached for 14 days, keyed by backend, region and title.
3. **Look up the rest concurrently**: `checker.py` sends the remaining films to TMDB from a bounded thread pool, within a 60-second time budget.
4. **Normalise and filter**: provider names are mapped to one canonical name each (`Disney+`, `Disney Plus` → `Disney Plus`), and only included-with-subscription listings are kept.
5. **Return only what you asked for**: the API returns the films on your chosen services, with poster URLs and Letterboxd links. The page renders them.

The CLI (`main.py`) and the web API (`app.py`) share the same scraper, backends, service mapping and checker, so a fix in one is a fix in both.

## Tech stack

| Layer | Choice |
| --- | --- |
| Backend | Python 3.10+, FastAPI, Uvicorn, `requests` |
| Data | Letterboxd (scraped HTML), TMDB watch-provider API (JustWatch data), optional SerpApi |
| Frontend | Plain HTML, CSS and JavaScript: no framework, no build step |
| App install | Web app manifest, service worker, iOS Home Screen meta tags |
| Cache | Upstash Redis (REST API) in production, a JSON file locally |
| Hosting | Render free web service (`render.yaml` Blueprint) |
| Quality | pytest (78 tests, no network calls), ruff, GitHub Actions |

## Running the web app locally

```bash
git clone https://github.com/zahrang/Letterboxd_Checker.git
cd Letterboxd_Checker
pip install -r requirements.txt
echo TMDB_API_KEY=your_tmdb_key > .env      # free key: themoviedb.org/settings/api
python -m uvicorn app:app --reload
```

Open http://127.0.0.1:8000 for the page, or http://127.0.0.1:8000/docs for interactive API docs.

### API

| Endpoint | What it returns |
| --- | --- |
| `GET /api/check?username=…&region=GB&services=Netflix,MUBI` | Matching films (title, year, services, poster URL, Letterboxd link), plus totals, failures and whether the check stopped early |
| `GET /api/services` | The canonical service names accepted by `/api/check` |
| `GET /api/health` | `{"status": "ok"}`, used by the host's health check |

Errors: `404` unknown user, `422` invalid input, `429` rate limited (with `Retry-After`), `502` Letterboxd or TMDB unreachable, `503` busy or backend unavailable.

### Deploying

`render.yaml` describes the whole service. In Render, choose **New → Blueprint**, pick the repo and enter `TMDB_API_KEY` when asked. Optional environment variables:

| Variable | Default | What it does |
| --- | --- | --- |
| `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN` | not set | Keep the cache in a free [Upstash](https://upstash.com/) Redis database so it survives restarts (otherwise it's `data/cache.json`) |
| `CHECK_TIME_LIMIT` | `60` | Seconds a check may spend on lookups before returning partial results |
| `RATE_LIMIT` | `12` | Checks allowed per IP per 10 minutes |
| `ENABLE_SERPAPI` + `SERPAPI_KEY` | off | Allow `backend=serpapi` (kept off on the public site so visitors can't use up its quota) |

## Design decisions

### Web app

**One deploy, no framework.** FastAPI serves both the API and the static page, so there's one URL, no CORS setup and nothing to build. The frontend is about 400 lines of plain JavaScript. It builds the page with `textContent` only, so data from the API is never parsed as HTML.

**TMDB on the public site.** TMDB's watch-provider data (from JustWatch) is free, has no monthly cap and includes posters. SerpApi's 100 searches a month would run out after a single visitor, so it's only available behind a server flag.

**Concurrency without a rewrite.** The existing backends use `requests`, so rather than rewriting them as async code, `checker.py` runs them in a bounded thread pool and returns the results in watchlist order. A cold 194-film check takes about 15–25 seconds instead of a couple of minutes one film at a time.

**A cache that survives a free host.** Render's free tier sleeps when idle and wipes its disk on restart. The cache lives in memory and is saved through a small "store" interface: a JSON file locally, and one JSON value in Upstash Redis in production, over its REST API with no extra dependency. If Upstash can't be reached, the app logs it and carries on.

**Protecting a public endpoint.** Every check makes many outbound requests, so a public URL needs limits:
- **Rate limit:** a sliding-window limit per IP (12 checks per 10 minutes). Invalid requests don't count towards it.
- **Concurrency cap:** at most 3 checks run at once, to protect the small instance.
- **Time budget:** 60 seconds of lookups per check. A check that hits it returns partial results, and its answers are cached so the next run finishes the job.
- **Page cap:** watchlists are cut off at 40 pages (about 1,100 films), and the page says so.
- **Username check:** usernames are checked against Letterboxd's format before any request, so a crafted value can't reach other pages on letterboxd.com.

**Installable, not native.** A PWA gives a Home Screen icon and full-screen launch with no App Store. The service worker uses stale-while-revalidate for the app shell, so the page opens instantly even while the server is waking up. It never caches API responses, so results are always fresh.

**Original design.** The icon, colours and layout are my own. There's no Letterboxd or streaming-service branding, and the footer credits TMDB and JustWatch as their terms require.

### Shared by the web app and the CLI

**Add-on filtering.** Prime Video lists channels like "MUBI add-on subscription" alongside included titles. A listing only counts if its price says it's included with a subscription or free, and anything mentioning an add-on is rejected. TMDB lists add-ons as separate "… Amazon Channel" providers, which aren't in the alias map, so they're dropped automatically.

**Caching strategy.**
- **Freshness:** each result is stored with a `checked_at` timestamp and treated as fresh for 14 days.
- **Every service is stored:** the cache keeps every recognised service, not only the ones asked for, so changing your services never forces a re-check.
- **"Nowhere" counts:** "not available anywhere" is cached too, because it's a real answer. Failed lookups aren't, so they're retried next time.
- **Keys:** cache keys include the backend and region, so switching either doesn't mix up results.
- **Clean-up:** entries not refreshed for 90 days are pruned.

**Title matching on TMDB.** Letterboxd sometimes lists a film under its festival year while TMDB uses the release year. If the exact-year search finds nothing, the search is repeated without the year and a result within one year is accepted.

**Why SerpApi at all?** Google's "Available on" panel reflects what's actually included in each region, including UK free services such as BBC iPlayer and ITVX, and labels each listing with its price type. It's the CLI's default backend; TMDB is the free, uncapped alternative.

## Command-line tool

The original version of the project: a terminal app with change detection between runs.

- **Change detection**: shows which films were added to or removed from your watchlist since the last run, and which films arrived on or left your services
- **Subscription suggestions**: which services you don't have would unlock the most of your watchlist
- **Export**: `--export results.csv` (or `.json`) writes every film's result
- **Fails gracefully**: temporary errors are retried with backoff, and the run stops cleanly if the API quota runs out or the key is rejected

### Configuration

API keys are read from environment variables, so they never end up in your code or in git. The easiest way is a `.env` file in the project folder (it's gitignored):

```
SERPAPI_KEY=your_serpapi_key
TMDB_API_KEY=your_tmdb_key
```

Then create `config_local.py` (also gitignored) with the settings you want to change from the defaults in `config.py`:

```python
USERNAME = "your_letterboxd_username"
REGION = "GB"
BACKEND = "serpapi"        # or "tmdb"
MY_SERVICES = ["Netflix", "Amazon Prime Video", "BBC iPlayer"]
CACHE_DAYS = 14
```

`MY_SERVICES` names must be the canonical names from `services.py` (e.g. `"Disney Plus"`, not `"Disney+"`). The program warns you at startup if one isn't.

### Usage

```bash
python main.py                                  # uses config.py
python main.py --username someone --region US   # override settings
python main.py --backend tmdb                   # use TMDB instead of SerpApi
python main.py --refresh                        # ignore the cache, re-check everything
python main.py --export results.csv             # also save every film's result (.csv or .json)
python main.py --help
```

### Example output

```
╭────────────────────────────────────────────────────╮
│ Letterboxd Watchlist Checker                       │
│ you | SerpApi (Google 'Available on') | Region: GB │
╰────────────────────────────────────────────────────╯

╭── Since last run: 2 added, 1 removed ──╮
│ + Maharaja (2024)                      │
│ + Billy Elliot (2000)                  │
│ - Novocaine (2025)                     │
╰────────────────────────────────────────╯

          Available in GB on your streaming services
┏━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━┓
┃ #    ┃ Film                               ┃ Services     ┃
┡━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━┩
│ 1    │ Drive Me Crazy (1999)              │ Disney Plus  │
│ 2    │ Maharaja (2024)                    │ Netflix      │
│ ...  │ ...                                │ ...          │
└──────┴────────────────────────────────────┴──────────────┘

Total: 194 films | Available: 50 | API calls this run: 2 | Region: GB
```

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest
```

78 tests cover the web API (response shape, errors, rate limiting, busy and time limits, static files and PWA files), the concurrent checker, the Upstash and file cache stores, add-on and rental filtering (using real SerpApi responses saved in `tests/fixtures/`), watchlist page parsing (using a saved Letterboxd page), retry logic, title and region parsing, cache expiry and pruning, change detection, suggestions and export. None of them make network calls. They run on every push via GitHub Actions along with `ruff check .`.

## Troubleshooting

**"User not found"**: check the username, and make sure the watchlist is public.

**The live site is slow to load**: the free server sleeps after about 15 minutes without visitors, and waking it takes up to a minute. After that, checks take a few seconds.

**"Too many checks"**: the public site allows 12 checks per 10 minutes per connection. Wait for the time shown.

**"SERPAPI_KEY isn't set"** (CLI): put it in `.env`, or set the environment variable in the same terminal you run the script from.

**"isn't a two-letter country code"**: use ISO codes such as `GB`, `US` or `DE` (`UK` is accepted and treated as `GB`).

## Credits

Streaming availability data comes from [JustWatch](https://www.justwatch.com/) via [TMDB](https://www.themoviedb.org/). This product uses the TMDB API but is not endorsed or certified by TMDB. Not affiliated with Letterboxd.
