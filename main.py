"""Letterboxd Watchlist Checker: which watchlist films are on my streaming services?"""

import argparse
import csv
import json
import os
import time
from collections import Counter
from dataclasses import dataclass, field

from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.progress import BarColumn, Progress, SpinnerColumn, TextColumn
from rich.table import Table

import config
import serpapi_backend
import tmdb_backend
from scraper import WatchlistError, fetch_watchlist
from services import BackendUnavailable, LookupFailed, check_my_services, normalise_region
from storage import Cache, compare_watchlists, load_watchlist, save_watchlist

BACKENDS = {
    "serpapi": (serpapi_backend.lookup, lambda: config.SERPAPI_KEY, "SerpApi (Google 'Available on')", 0.5),
    "tmdb": (tmdb_backend.lookup, lambda: config.TMDB_API_KEY, "TMDB watch providers", 0.1),
}

console = Console()


@dataclass
class CheckResult:
    results: dict = field(default_factory=dict)   # {title: [every recognised service]}
    failed: list = field(default_factory=list)    # titles that couldn't be checked
    changes: dict = field(default_factory=dict)   # {title: (gained, lost)} vs. last lookup
    api_calls: int = 0
    stop_reason: str = None


def _region(value):
    try:
        return normalise_region(value)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from e


def parse_args(argv=None):
    p = argparse.ArgumentParser(
        description="Check which films on a Letterboxd watchlist are on your streaming services.")
    p.add_argument("--username", default=config.USERNAME, help="Letterboxd username (default: config.USERNAME)")
    p.add_argument("--region", type=_region, default=config.REGION, help="two-letter country code, e.g. GB or US")
    p.add_argument("--backend", choices=BACKENDS, default=config.BACKEND, help="availability data source")
    p.add_argument("--refresh", action="store_true", help="ignore the cache and re-check every film")
    p.add_argument("--cache-days", type=int, default=config.CACHE_DAYS, help="how long a cached result stays valid")
    p.add_argument("--export", metavar="FILE", help="also write every film's results to FILE (.json or .csv)")
    args = p.parse_args(argv)
    args.region = _region(args.region)  # the default from config isn't run through `type`
    return args


def _capped(lines, limit=15):
    if len(lines) > limit:
        return lines[:limit] + [f"[dim]  ...and {len(lines) - limit} more[/dim]"]
    return lines


def show_changes(previous, current):
    if previous is None:
        console.print("[dim]First run: saved your watchlist so future runs can show what changed.[/dim]\n")
        return
    added, removed = compare_watchlists(previous, current)
    if not added and not removed:
        console.print("[dim]No watchlist changes since last run.[/dim]\n")
        return
    lines = (_capped([f"[green]+ {escape(f)}[/green]" for f in added])
             + _capped([f"[red]- {escape(f)}[/red]" for f in removed]))
    console.print(Panel(
        "\n".join(lines),
        title=f"Since last run: {len(added)} added, {len(removed)} removed",
        border_style="magenta",
    ))
    console.print()


def check_films(films, args, cache):
    """Look up each film, using the cache where fresh."""
    lookup, get_key, _, delay = BACKENDS[args.backend]
    api_key = get_key()
    out = CheckResult()

    with Progress(SpinnerColumn(), TextColumn("{task.description}"), BarColumn(),
                  TextColumn("{task.completed}/{task.total}"), console=console) as progress:
        task = progress.add_task("[green]Checking availability...", total=len(films))
        for title in films:
            cached = None if args.refresh else cache.get(args.backend, args.region, title)
            if cached is not None:
                out.results[title] = cached
            elif out.stop_reason:
                out.failed.append(title)
            else:
                try:
                    services = lookup(title, args.region, api_key)
                    out.api_calls += 1
                    before = cache.previous(args.backend, args.region, title)
                    if before is not None and set(before) != set(services):
                        gained = [s for s in services if s not in before]
                        lost = [s for s in before if s not in services]
                        out.changes[title] = (gained, lost)
                    cache.put(args.backend, args.region, title, services)
                    out.results[title] = services
                    time.sleep(delay)
                except LookupFailed as e:
                    out.api_calls += 1
                    out.failed.append(title)
                    progress.console.print(f"[yellow]  Couldn't check {escape(title)}: {escape(str(e))}[/yellow]")
                except BackendUnavailable as e:
                    out.stop_reason = str(e)
                    out.failed.append(title)
            progress.advance(task)

    return out


def _film_cell(title, links):
    url = links.get(title)
    return f"[link={url}]{escape(title)}[/link]" if url else escape(title)


def show_results(results, links, args):
    mine = set(config.MY_SERVICES)
    available = [(t, [s for s in svcs if s in mine]) for t, svcs in results.items()]
    available = [(t, svcs) for t, svcs in available if svcs]

    if not available:
        if results:
            console.print("\n[yellow]None of the checked films are currently on your services.[/yellow]")
        return 0

    table = Table(title=f"Available in {args.region} on your streaming services", border_style="green")
    table.add_column("#", style="dim", width=4)
    table.add_column("Film", style="bold white")
    table.add_column("Services", style="cyan")
    for i, (title, services) in enumerate(available, 1):
        table.add_row(str(i), _film_cell(title, links), ", ".join(services))
    console.print()
    console.print(table)
    return len(available)


def availability_changes(changes, my_services):
    """Keep only the gains/losses on your own services. {title: (gained, lost)}."""
    mine = set(my_services)
    relevant = {}
    for title, (gained, lost) in changes.items():
        gained = [s for s in gained if s in mine]
        lost = [s for s in lost if s in mine]
        if gained or lost:
            relevant[title] = (gained, lost)
    return relevant


def show_availability_changes(changes):
    relevant = availability_changes(changes, config.MY_SERVICES)
    if not relevant:
        return
    lines = []
    for title, (gained, lost) in relevant.items():
        if gained:
            lines.append(f"[green]+ {escape(title)}: now on {', '.join(gained)}[/green]")
        if lost:
            lines.append(f"[red]- {escape(title)}: left {', '.join(lost)}[/red]")
    console.print()
    console.print(Panel("\n".join(_capped(lines)), title="Availability changes on your services",
                        border_style="yellow"))


def suggest_services(results, my_services, top=3):
    """Rank services you don't have by how many of your films they'd add
    (films not already on one of your services). [(service, count)]"""
    mine = set(my_services)
    counts = Counter()
    for services in results.values():
        if mine.intersection(services):
            continue
        for s in services:
            if s not in mine:
                counts[s] += 1
    return counts.most_common(top)


def show_suggestions(results):
    suggestions = suggest_services(results, config.MY_SERVICES)
    if not suggestions:
        return
    text = "  ".join(f"[cyan]{s}[/cyan] +{n}" for s, n in suggestions)
    console.print(f"\n[dim]Films you'd unlock by adding a service:[/dim] {text}")


def export_results(path, watchlist, check):
    """Write one row per watchlist film to `path` (.json or .csv)."""
    mine = set(config.MY_SERVICES)
    rows = []
    for title, url in watchlist.items():
        services = check.results.get(title)
        rows.append({
            "title": title,
            "url": url,
            "checked": services is not None,
            "my_services": [s for s in services if s in mine] if services else [],
            "all_services": services or [],
        })

    if path.lower().endswith(".csv"):
        with open(path, "w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]) if rows else ["title"])
            writer.writeheader()
            for row in rows:
                writer.writerow({**row, "my_services": "; ".join(row["my_services"]),
                                 "all_services": "; ".join(row["all_services"])})
    else:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(rows, f, indent=2, ensure_ascii=False)


def warn_about_config():
    for name, suggestion in check_my_services(config.MY_SERVICES):
        hint = f'use "{suggestion}"' if suggestion else "not a known service, see services.py"
        console.print(f'[yellow]MY_SERVICES entry "{escape(name)}" will never match ({hint}).[/yellow]')


def main(argv=None):
    args = parse_args(argv)
    _, get_key, backend_label, _ = BACKENDS[args.backend]

    console.print(Panel.fit(
        f"[bold cyan]Letterboxd Watchlist Checker[/bold cyan]\n"
        f"[dim]{escape(args.username)} | {backend_label} | Region: {args.region}[/dim]",
        border_style="cyan",
    ))
    console.print()

    if args.username == config.PLACEHOLDER_USERNAME:
        console.print("[red]Set your Letterboxd username first: pass --username, or put "
                      "USERNAME = \"...\" in config_local.py (see README).[/red]")
        return 1

    warn_about_config()

    if not get_key():  # still worth running: cached results can be shown
        env = "SERPAPI_KEY" if args.backend == "serpapi" else "TMDB_API_KEY"
        console.print(f"[yellow]{env} isn't set, so only cached results can be shown. "
                      f"Put it in a .env file, or set it first, e.g. PowerShell: $env:{env}=\"...\"  "
                      f"bash: export {env}=...[/yellow]\n")

    try:
        with console.status("[cyan]Fetching watchlist..."):
            watchlist = fetch_watchlist(args.username)
    except WatchlistError as e:
        console.print(f"[red]Couldn't fetch the watchlist: {escape(str(e))}[/red]")
        return 1
    if not watchlist:
        console.print("[yellow]That watchlist is empty (or private).[/yellow]")
        return 0

    watchlist_file = config.watchlist_file(args.username)
    legacy = config.LEGACY_WATCHLIST_FILE if args.username == config.USERNAME else None
    previous = load_watchlist(watchlist_file, legacy_path=legacy)
    show_changes(previous, list(watchlist))
    save_watchlist(watchlist_file, watchlist)

    cache = Cache(config.CACHE_FILE, args.cache_days, prune_days=config.CACHE_PRUNE_DAYS)
    try:
        check = check_films(list(watchlist), args, cache)
    finally:
        cache.save()  # keep whatever we paid for, even on Ctrl+C

    found = show_results(check.results, watchlist, args)
    show_availability_changes(check.changes)
    show_suggestions(check.results)

    if args.export:
        export_results(args.export, watchlist, check)
        console.print(f"\n[dim]Wrote results to {escape(os.path.abspath(args.export))}[/dim]")

    console.print()
    if check.stop_reason:
        console.print(f"[red]Stopped making lookups: {escape(check.stop_reason)}[/red]")
    if check.failed:
        console.print(f"[yellow]{len(check.failed)} film(s) couldn't be checked and will be retried next run.[/yellow]")
    console.print(Panel(
        f"[dim]Total: {len(watchlist)} films | Available: {found} | "
        f"API calls this run: {check.api_calls} | Region: {args.region}[/dim]",
        border_style="dim",
    ))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
