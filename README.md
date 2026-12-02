# Letterboxd Watchlist Checker

A command-line tool that reads your public Letterboxd watchlist and shows which films are included on the streaming services you actually subscribe to, ignoring rentals, purchases and paid add-on channels.

<!-- TODO: add a screenshot or GIF of a run here, e.g. ![demo](docs/demo.gif) -->

## Features

- **Change detection**: every run shows which films were added to or removed from your watchlist since the last run, and which films arrived on or left your services
- **Two availability backends**:
  - [SerpApi](https://serpapi.com/), which reads Google's "Available on" panel
  - [TMDB](https://www.themoviedb.org/), which uses JustWatch provider data, is free and has no monthly cap
- **Add-on filtering**: only counts films that come with the subscription itself (for example, Prime Video but not a "MUBI add-on")
- **Persistent cache**: results are saved to disk with a timestamp and reused for `CACHE_DAYS` (14 by default), so a normal run only looks up new films and stale entries
- **Subscription suggestions**: shows which services you don't have would unlock the most of your watchlist
- **Export**: `--export results.csv` (or `.json`) writes every film's result for use elsewhere
- **Clickable titles**: film names in the results table link to their Letterboxd pages (in terminals that support links)
- **Fails gracefully**: temporary errors (rate limits, server errors) are retried with backoff, films that still fail are retried on the next run, and the run stops cleanly if the API quota runs out or the key is rejected

## Prerequisites

- Python 3.10+
- A [SerpApi](https://serpapi.com/) API key (free tier: 100 searches/month) **or** a [TMDB](https://www.themoviedb.org/settings/api) API key (free)

## Installation

```bash
git clone https://github.com/zahrang/Letterboxd_Checker.git
cd Letterboxd_Checker
pip install -r requirements.txt
```

## Configuration

API keys are read from environment variables, so they never end up in your code or in git. The easiest way is a `.env` file in the project folder (it's gitignored):

```
SERPAPI_KEY=your_serpapi_key
TMDB_API_KEY=your_tmdb_key
```

Or set them in your shell:

```powershell
# PowerShell
$env:SERPAPI_KEY = "your_serpapi_key"
$env:TMDB_API_KEY = "your_tmdb_key"      # only needed for --backend tmdb
```

```bash
# bash / zsh
export SERPAPI_KEY="your_serpapi_key"
export TMDB_API_KEY="your_tmdb_key"
```

Then create `config_local.py` (also gitignored) with the settings you want to change from the defaults in `config.py`:

```python
USERNAME = "your_letterboxd_username"
REGION = "GB"
BACKEND = "serpapi"        # or "tmdb"
MY_SERVICES = ["Netflix", "Amazon Prime Video", "BBC iPlayer"]
CACHE_DAYS = 14
```

`MY_SERVICES` names must be the canonical names from `services.py` (e.g. `"Disney Plus"`, not `"Disney+"`); the program warns you at startup if one isn't.

## Usage

```bash
python main.py                                  # uses config.py
python main.py --username someone --region US   # override settings
python main.py --backend tmdb                   # use TMDB instead of SerpApi
python main.py --refresh                        # ignore the cache, re-check everything
python main.py --export results.csv             # also save every film's result (.csv or .json)
python main.py --help
```

### Web app

The same checker also runs as a web app (FastAPI backend + a plain HTML/CSS/JS page in `web/`):

```bash
python -m uvicorn app:app --reload   # needs TMDB_API_KEY in the environment or .env
```

Open http://127.0.0.1:8000 for the page, or http://127.0.0.1:8000/docs for the API. It deploys to Render with `render.yaml`.

Optional environment variables for the web app:

| Variable | Default | What it does |
| --- | --- | --- |
| `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN` | not set | Keep the cache in a free [Upstash](https://upstash.com/) Redis database so it survives restarts (otherwise it's `data/cache.json`) |
| `CHECK_TIME_LIMIT` | `60` | Seconds a check may spend on lookups before returning partial results |
| `RATE_LIMIT` | `12` | Checks allowed per IP per 10 minutes |

## How it works

1. Scrapes the HTML pages of your public Letterboxd watchlist (`letterboxd.com/<user>/watchlist/page/N/`).
2. Compares the result with the watchlist saved by the last run (`data/watchlist_<username>.json`) and prints what was added or removed.
3. For each film, uses the cached result (`data/cache.json`) if it's newer than `CACHE_DAYS`. Otherwise it asks the chosen backend.
4. Keeps only listings that are included with a subscription or free, maps provider names to a common form (`Disney+` → `Disney Plus`), and filters them to `MY_SERVICES`.
5. Prints a table of matches, any films that arrived on or left your services since they were last checked, the services that would unlock the most extra films, and a summary line showing how many API calls the run used.

## Example output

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

## Design decisions

**Why SerpApi?** Google's "Available on" panel reflects what's actually included in each region, including UK free services such as BBC iPlayer and ITVX, and labels each listing with its price type. Google has no public API for it, so SerpApi provides it as structured JSON.

**Why also TMDB?** SerpApi's free tier allows 100 searches a month, while a typical watchlist has 150–200 films. TMDB's watch-provider data is free with no monthly cap, so it's a fallback you can switch to with `--backend tmdb`. Both backends return the same canonical service names, so the rest of the program doesn't depend on which one is used.

**Add-on filtering.** Prime Video lists channels like "MUBI add-on subscription" alongside included titles. A listing only counts if its price says it's included with a subscription or free, and anything mentioning an add-on is rejected. TMDB lists add-ons as separate "… Amazon Channel" providers, which aren't in the alias map, so they're dropped automatically.

**Caching strategy.** Looking up every film on every run would use up a month's SerpApi quota in one go. Instead:
- each result is stored on disk with a `checked_at` timestamp and treated as fresh for `CACHE_DAYS`;
- the cache stores *every* recognised service rather than only yours, so editing `MY_SERVICES` never forces a re-check;
- "not available anywhere" is cached too (it's a real answer), while failed lookups aren't, so they're retried next run;
- cache keys include the backend and region, so switching either doesn't mix up results;
- the cache is saved even if you press Ctrl+C mid-run, so lookups you've already paid for aren't lost;
- entries that haven't been refreshed for `CACHE_PRUNE_DAYS` (90), e.g. films you've removed, are deleted so the file doesn't grow forever.

**Title matching on TMDB.** Letterboxd sometimes lists a film under its festival year while TMDB uses the release year. If the exact-year search finds nothing, the search is repeated without the year and a result within one year is accepted.

Together with change detection, a typical run only looks up newly added films plus whatever has expired.

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest
```

The tests cover add-on and rental filtering (using real SerpApi responses saved in `tests/fixtures/`), watchlist page parsing (using a saved Letterboxd page), retry logic, title and region parsing, watchlist comparison, cache expiry and pruning, availability changes, suggestions and export. They don't make any network calls, and they run on every push via GitHub Actions along with `ruff check .`.

## Troubleshooting

**"SERPAPI_KEY isn't set"**: put it in `.env`, or set the environment variable in the same terminal you run the script from (see Configuration).

**"isn't a two-letter country code"**: use ISO codes such as `GB`, `US` or `DE` (`UK` is accepted and treated as `GB`).

**Quota used up**: the run stops making lookups, keeps everything already cached, and checks the remaining films next time. You can see your usage at [serpapi.com/dashboard](https://serpapi.com/dashboard), or switch with `--backend tmdb`.

**Letterboxd user not found**: check the username and make sure your watchlist is public.
