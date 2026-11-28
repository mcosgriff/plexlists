"""Suggest show files for what's already in Plex, using IMDb's data.

Each TV show in Plex without a show file gets one with playlists built from IMDb's
episode ratings (its top-rated episodes, and each season's best). The films in
Plex get a movies file of rule playlists (best rated, by decade, by genre) sized
to what you have. Nothing in Plex changes: these are files to preview, edit or
delete, then build like any other show.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from plexlists import config
from plexlists.imdb import SERIES_TYPES, Database
from plexlists.models import FILM_MIN_VOTES, IMDB_RE, Show
from plexlists.titles import norm

MIN_EPISODES = 10  # rated episodes a show needs before it's worth a top list
MIN_FILMS = 10  # films you have that a movies playlist needs
MOVIES_SLUG = "imdb-picks"
GENRES = (
    "Action",
    "Adventure",
    "Animation",
    "Comedy",
    "Crime",
    "Documentary",
    "Drama",
    "Family",
    "Fantasy",
    "Horror",
    "Musical",
    "Mystery",
    "Romance",
    "Sci-Fi",
    "Thriller",
    "War",
    "Western",
)

Progress = Callable[[str, int, int], None]  # (what, done, total); total 0 = unknown


@dataclass(frozen=True)
class PlexTitle:
    """A show or film in a Plex library."""

    title: str
    year: int | None
    imdb: str  # "" if Plex doesn't know its IMDb ID


@dataclass(frozen=True)
class Suggestion:
    """A show file to write: `text` is the TOML."""

    slug: str
    title: str
    playlists: tuple[str, ...]  # the names of its playlists
    detail: str  # what it's based on, e.g. "IMDb tt0092455 · 176 rated episodes"
    text: str
    movies: bool = False

    @property
    def path(self) -> Path:
        return config.user_shows_dir() / f"{self.slug}.toml"


@dataclass(frozen=True)
class Skipped:
    title: str
    why: str


@dataclass
class Suggestions:
    shows: list[Suggestion]
    skipped: list[Skipped]  # TV shows in Plex that got no suggestion, and why
    covered: int  # TV shows in Plex that already have a show file


# ----------------------------------------------------------------------- Plex


def imdb_guid(item: Any) -> str:
    """The IMDb ID Plex has for an item (fetched with includeGuids), or ""."""
    for g in getattr(item, "guids", None) or []:
        gid = str(getattr(g, "id", ""))
        if gid.startswith("imdb://") and IMDB_RE.match(gid[7:]):
            return gid[7:]
    return ""


def plex_titles(plex: Any, kind: str) -> list[PlexTitle]:
    """Every show ("show") or film ("movie") in the server's libraries of that kind."""
    out = []
    for section in plex.library.sections():
        if section.type == kind:
            for item in section.all(includeGuids=True):
                out.append(PlexTitle(item.title, getattr(item, "year", None), imdb_guid(item)))
    return out


# ------------------------------------------------------------------ TOML text


def _q(text: str) -> str:
    """A TOML basic string (JSON's escapes are valid TOML)."""
    return json.dumps(text, ensure_ascii=False)


def _inline(rule: dict[str, Any]) -> str:
    def value(v: Any) -> str:
        if isinstance(v, str):
            return _q(v)
        if isinstance(v, list | tuple):
            return "[" + ", ".join(value(x) for x in v) + "]"
        if isinstance(v, bool):
            return "true" if v else "false"
        return str(v)

    return "{ " + ", ".join(f"{k} = {value(v)}" for k, v in rule.items()) + " }"


def _playlist(key: str, name: str, rule: dict[str, Any], poster_from: str = "") -> str:
    lines = ["", "[[playlists]]", f"key = {_q(key)}", f"name = {_q(name)}"]
    if poster_from:
        lines.append(f"poster_from = {_q(poster_from)}")
    lines.append(f"rule = {_inline(rule)}")
    return "\n".join(lines) + "\n"


HEADER = (
    "# Suggested by plexlists on {today} from your Plex library and IMDb's ratings.\n"
    "# Edit it like any show file, or delete it if you don't want it.\n"
)


def slugify(title: str, taken: set[str]) -> str:
    """A command-line name for a title, unlike any in `taken`: 'Doctor Who' -> 'doctor-who'."""
    ascii_title = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    base = re.sub(r"[^a-z0-9]+", "-", ascii_title.lower()).strip("-")[:40].strip("-") or "show"
    slug, n = base, 1
    while slug in taken:
        n += 1
        slug = f"{base}-{n}"
    return slug


# ----------------------------------------------------------------------- shows


def _series(db: Database, item: PlexTitle) -> str:
    """The IMDb series for a Plex show: by the ID Plex has, else by exact title."""
    if item.imdb:
        t = db.title(item.imdb)
        if t is not None and t.type in SERIES_TYPES:
            return t.id
    found = db.find_series(item.title)
    return found.id if found else ""


def suggest_show(db: Database, item: PlexTitle, slug: str) -> Suggestion | Skipped:
    series = _series(db, item)
    if not series:
        return Skipped(item.title, "not found on IMDb")
    episodes = [e for e in db.episodes(series) if e.season]
    if len(episodes) < MIN_EPISODES:
        return Skipped(item.title, f"only {len(episodes)} rated episodes on IMDb")
    seasons = len({e.season for e in episodes})
    top = 20 if len(episodes) >= 60 else 10
    info = db.title(series)
    minutes = info.minutes if info and info.minutes and info.minutes <= 120 else 0

    text = HEADER.format(today=date.today().isoformat())
    text += f"\n[show]\ntitle = {_q(item.title)}\nimdb = {_q(series)}\n"
    if minutes:
        text += f"episode_minutes = {minutes}\n"
    names = [f"Top {top} on IMDb"]
    # From the episodes you have: a library often holds only some seasons.
    text += _playlist("top", names[0], {"top": top, "owned": True}, poster_from="show")
    if seasons >= 3:
        names.append("Best of Each Season")
        rule = {"per_season": 1, "owned": True}
        text += _playlist("season-best", names[-1], rule, poster_from="show")
    return Suggestion(
        slug=slug,
        title=item.title,
        playlists=tuple(names),
        detail=f"IMDb {series} · {len(episodes)} rated episodes, {seasons} season"
        + "s" * (seasons != 1),
        text=text,
    )


def suggest_shows(
    db: Database,
    plex_shows: list[PlexTitle],
    shows: dict[str, Show],
    progress: Progress | None = None,
) -> Suggestions:
    """A show file for each Plex show that has none yet (by IMDb ID or title)."""
    ids = {s.imdb for s in shows.values() if s.imdb}
    titles = {norm(s.title) for s in shows.values() if not s.movies}
    folder = config.user_shows_dir()
    taken = set(shows) | ({f.stem for f in folder.glob("*.toml")} if folder.is_dir() else set())
    out = Suggestions([], [], 0)
    seen: set[str] = set()
    for n, item in enumerate(sorted(plex_shows, key=lambda t: norm(t.title))):
        if progress:
            progress(f"Checking {item.title}", n, len(plex_shows))
        if norm(item.title) in seen:
            continue  # the same show in two libraries
        seen.add(norm(item.title))
        if norm(item.title) in titles or (item.imdb and item.imdb in ids):
            out.covered += 1
            continue
        found = suggest_show(db, item, slugify(item.title, taken))
        if isinstance(found, Skipped):
            out.skipped.append(found)
        else:
            taken.add(found.slug)
            out.shows.append(found)
    return out


# ---------------------------------------------------------------------- movies


def suggest_movies(
    db: Database, plex_movies: list[PlexTitle], shows: dict[str, Show]
) -> Suggestion | None:
    """A movies file of rule playlists that each hold at least MIN_FILMS of your films.

    None if it exists already, or you don't have enough films IMDb knows."""
    if MOVIES_SLUG in shows or (config.user_shows_dir() / f"{MOVIES_SLUG}.toml").exists():
        return None
    owned = {}
    for item in plex_movies:
        if item.imdb and item.imdb not in owned:
            t = db.title(item.imdb)
            if t is not None and t.type == "movie" and t.votes >= FILM_MIN_VOTES:
                owned[item.imdb] = t
    if len(owned) < MIN_FILMS:
        return None

    decades = Counter((t.year // 10) * 10 for t in owned.values() if t.year)
    genres = Counter(g for t in owned.values() for g in t.genres if g in GENRES)

    text = HEADER.format(today=date.today().isoformat())
    text += '\n[show]\ntitle = "IMDb Picks"\nmovies = true\nprefix = "IMDb Picks: "\n'
    names = ["Best Rated"]
    text += _playlist("best", names[0], {"top": 50, "order": "rating"})
    for decade in sorted(d for d, n in decades.items() if n >= MIN_FILMS):
        names.append(f"Best of the {decade}s")
        rule = {"years": [decade, decade + 9], "top": 25, "order": "rating"}
        text += _playlist(f"{decade}s", names[-1], rule)
    for genre, _ in sorted(
        ((g, n) for g, n in genres.items() if n >= MIN_FILMS), key=lambda gn: -gn[1]
    ):
        names.append(f"Best {genre}")
        rule = {"genres": [genre], "top": 25, "order": "rating"}
        text += _playlist(slugify(genre, set()), names[-1], rule)
    return Suggestion(
        slug=MOVIES_SLUG,
        title="IMDb Picks",
        playlists=tuple(names),
        detail=f"{len(owned)} of your films are on IMDb with {FILM_MIN_VOTES}+ votes",
        text=text,
        movies=True,
    )


# ------------------------------------------------------------------------ all


def suggest(
    plex: Any,
    db: Database,
    shows: dict[str, Show],
    movies: bool = True,
    progress: Progress | None = None,
) -> Suggestions:
    """Everything to suggest for this server: shows first, then the movies file."""
    if progress:
        progress("Reading your TV libraries", 0, 0)
    found = suggest_shows(db, plex_titles(plex, "show"), shows, progress)
    if movies:
        if progress:
            progress("Reading your movie libraries", 0, 0)
        picks = suggest_movies(db, plex_titles(plex, "movie"), shows)
        if picks is not None:
            found.shows.append(picks)
    return found


def write(suggestion: Suggestion) -> Path:
    """Save a suggestion in the user's shows folder. Never replaces a file."""
    path = suggestion.path
    config.ensure_private_dir(path.parent)
    with path.open("x", encoding="utf-8") as f:
        f.write(suggestion.text)
    return path
