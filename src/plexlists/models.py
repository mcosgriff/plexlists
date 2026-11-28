"""Show and playlist definitions, loaded from TOML files.

A show file looks like this (see src/plexlists/shows/ for full examples):

    [show]
    title = "Star Trek: The Next Generation"   # as it appears in Plex
    label = "Star Trek: TNG"                    # short name for tables and posters
    prefix = "TNG: "                            # playlist name prefix in Plex
    episode_minutes = 45
    long_episodes = ["Encounter at Farpoint"]   # double length when stored as one file
    colors = { top = "#1a2140", bottom = "#05060f", accent = "#f2a93b", text = "#f4f1ea" }

    [films.first_contact]
    name = "Star Trek: First Contact"
    search = "First Contact"                    # word to search the movie library for
    year = 1996
    minutes = 111

    [[playlists]]
    key = "borg"
    name = "The Borg"
    description = "Every Borg episode in order, plus First Contact"
    poster_from = "Q Who"                       # optional: artwork for the generated poster
    episodes = [
        [2, "Q Who", "First contact with the Borg"],   # [season, title, note?]
        [3, "The Best of Both Worlds (1)"],
        { film = "first_contact" },                    # a film from [films]
    ]

The file name (minus .toml) is the show's key on the command line.

A movies file has no TV show behind it, only films: set `movies = true`, and
write each film straight into a playlist's `films` list. `imdb` matches the film
in Plex by its IMDb ID, so titles and years don't have to agree; without it, or
when Plex has no IMDb ID for the film, it's found by `search` and `year`.

    [show]
    title = "Holiday Movies"
    movies = true
    prefix = ""

    [[playlists]]
    key = "christmas"
    name = "Christmas Movies"
    poster_from = "Elf"                         # a film's name or key
    films = [
        { name = "Elf", year = 2003, imdb = "tt0319343", minutes = 97 },
        { name = "Die Hard", year = 1988, imdb = "tt0095016", note = "Yes, it is" },
    ]

Build one as a collection (`build --collection`) and it goes in the movie
library that holds its films; as a playlist it works like any other.

A playlist can instead be built from IMDb's data, with a `rule` in place of the
list (it needs `plexlists imdb update` first). For a TV show, it picks episodes
by their IMDb rating; `imdb` in [show] says which series (without it, the one on
IMDb with the show's exact title):

    [show]
    title = "Star Trek: The Next Generation"
    imdb = "tt0092455"

    [[playlists]]
    key = "top"
    name = "Top 25 on IMDb"
    rule = { top = 25, min_votes = 1000, order = "aired" }
    # top          how many (0 or left out: every episode that qualifies)
    # min_rating   only episodes rated at least this, out of 10
    # min_votes    only episodes with at least this many votes
    # seasons      [first, last]: only these seasons
    # order        "aired" (default) or "rating" (best first)

The episodes are matched by title like any others, and the list follows IMDb's
ratings each time the data is updated.

`poster_from` picks the Plex artwork behind a generated poster: an episode title
(its still), a key from [films] (the film's art), or "show" (the show's
background). Without it, the playlist's first episode is used.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from plexlists.titles import norm, split_part

KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
IMDB_RE = re.compile(r"^tt\d{7,}$")
DEFAULT_COLORS = ("#1b1f2a", "#05070b", "#d4a017", "#f2f2f2")


class ShowFileError(ValueError):
    """A show file is malformed. The message names the file and the problem."""


@dataclass(frozen=True)
class Film:
    name: str
    search: str
    year: int
    minutes: int = 120
    imdb: str = ""  # IMDb ID, e.g. "tt0319343"; "" = match by search word and year


@dataclass(frozen=True)
class Ep:
    season: int | None
    title: str
    note: str = ""
    film: str | None = None  # key into Show.films; title is unused for films


RULE_ORDERS = ("aired", "rating")


@dataclass(frozen=True)
class Rule:
    """A playlist built from IMDb's ratings instead of a list. See imdb.apply_rules."""

    top: int = 0  # 0 = every episode that qualifies
    min_rating: float = 0.0
    min_votes: int = 0
    seasons: tuple[int, int] | None = None
    order: str = "aired"

    def describe(self) -> str:
        """'The 25 highest-rated episodes on IMDb, in the order they aired'."""
        text = (
            f"The {self.top} highest-rated episodes on IMDb"
            if self.top
            else "Episodes chosen by their IMDb rating"
        )
        if self.min_rating:
            text += f", rated {self.min_rating:g} or higher"
        if self.seasons:
            first, last = self.seasons
            text += f", season {first}" if first == last else f", seasons {first}–{last}"
        return text + (", in the order they aired" if self.order == "aired" else ", best first")


@dataclass(frozen=True)
class Playlist:
    key: str
    name: str  # without the show prefix
    description: str
    episodes: tuple[Ep, ...]
    poster_from: str = ""  # episode title, film key or "show"; "" = first episode
    rule: Rule | None = None  # built from IMDb: `episodes` are filled in from its data
    unresolved: str = ""  # why a rule playlist has no episodes, e.g. no IMDb data yet


@dataclass(frozen=True)
class Show:
    slug: str
    title: str
    label: str
    prefix: str
    playlists: dict[str, Playlist]
    films: dict[str, Film] = field(default_factory=dict)
    episode_minutes: int = 44
    long_episodes: frozenset[str] = frozenset()  # normalized titles
    colors: tuple[str, str, str, str] = DEFAULT_COLORS  # top, bottom, accent, text
    source: Path | None = None
    movies: bool = False  # only films, no TV show in Plex
    imdb: str = ""  # the series' IMDb ID, for rule playlists

    def plex_name(self, key: str) -> str:
        return self.prefix + self.playlists[key].name

    def display(self, e: Ep) -> str:
        return self.films[e.film].name if e.film else e.title

    def minutes(self, e: Ep) -> int:
        if e.film:
            return self.films[e.film].minutes
        base, part = split_part(e.title)
        double = part is None and norm(base) in self.long_episodes
        return self.episode_minutes * (2 if double else 1)

    def runtime(self, key: str) -> int:
        return sum(self.minutes(e) for e in self.playlists[key].episodes)


# --------------------------------------------------------------------- loading


def _req(table: dict[str, Any], key: str, typ: type, where: str) -> Any:
    if key not in table:
        raise ShowFileError(f"{where}: missing '{key}'")
    val = table[key]
    if not isinstance(val, typ) or (typ is int and isinstance(val, bool)):
        raise ShowFileError(f"{where}: '{key}' must be a {typ.__name__}, got {val!r}")
    return val


def _opt(table: dict[str, Any], key: str, typ: type, default: Any, where: str) -> Any:
    return _req(table, key, typ, where) if key in table else default


def _film(f: dict[str, Any], where: str) -> Film:
    imdb = _opt(f, "imdb", str, "", where)
    if imdb and not IMDB_RE.match(imdb):
        raise ShowFileError(f"{where}: imdb must look like 'tt0319343', got {imdb!r}")
    return Film(
        name=_req(f, "name", str, where),
        search=_opt(f, "search", str, _req(f, "name", str, where), where),
        year=_req(f, "year", int, where),
        minutes=_opt(f, "minutes", int, 120, where),
        imdb=imdb,
    )


def _number(table: dict[str, Any], key: str, where: str) -> float:
    val = table.get(key, 0)
    if isinstance(val, bool) or not isinstance(val, int | float) or not 0 <= val <= 10:
        raise ShowFileError(f"{where}: '{key}' must be a number from 0 to 10, got {val!r}")
    return float(val)


def _count(table: dict[str, Any], key: str, where: str) -> int:
    val = _opt(table, key, int, 0, where)
    if val < 0:
        raise ShowFileError(f"{where}: '{key}' can't be negative, got {val}")
    return val


def _range(table: dict[str, Any], key: str, where: str) -> tuple[int, int] | None:
    val = _opt(table, key, list, None, where)
    if val is None:
        return None
    if (
        len(val) != 2
        or not all(isinstance(v, int) and not isinstance(v, bool) for v in val)
        or val[0] > val[1]
    ):
        raise ShowFileError(f"{where}: '{key}' must be [first, last], got {val!r}")
    return val[0], val[1]


def _rule(raw: Any, where: str) -> Rule:
    where = f"{where} rule"
    if not isinstance(raw, dict):
        raise ShowFileError(f"{where}: must be a table, like {{ top = 25 }}")
    allowed = {"top", "min_rating", "min_votes", "seasons", "order"}
    if unknown := sorted(set(raw) - allowed):
        raise ShowFileError(
            f"{where}: unknown {', '.join(unknown)} (can be {', '.join(sorted(allowed))})"
        )
    order = _opt(raw, "order", str, "aired", where)
    if order not in RULE_ORDERS:
        raise ShowFileError(f"{where}: 'order' must be one of {', '.join(RULE_ORDERS)}")
    return Rule(
        top=_count(raw, "top", where),
        min_rating=_number(raw, "min_rating", where),
        min_votes=_count(raw, "min_votes", where),
        seasons=_range(raw, "seasons", where),
        order=order,
    )


def _inline_key(film: Film) -> str:
    """Key for a film written straight into a playlist: its IMDb ID, or name and year."""
    if film.imdb:
        return film.imdb
    return re.sub(r"[^a-z0-9]+", "_", f"{film.name} {film.year}".lower()).strip("_")


def _entry(raw: Any, where: str, films: dict[str, Film], movies: bool) -> Ep:
    if isinstance(raw, dict) and "film" not in raw:
        film = _film(raw, where)
        fkey = _inline_key(film)
        if films.setdefault(fkey, film) != film:
            raise ShowFileError(f"{where}: '{film.name}' differs from another entry for {fkey}")
        return Ep(None, film.name, _opt(raw, "note", str, "", where), film=fkey)
    if isinstance(raw, dict):
        fkey = _req(raw, "film", str, where)
        if fkey not in films:
            raise ShowFileError(f"{where}: unknown film '{fkey}' (define it under [films.{fkey}])")
        return Ep(None, films[fkey].name, _opt(raw, "note", str, "", where), film=fkey)
    if movies:
        raise ShowFileError(
            f'{where}: a movies file has only films: {{ name = "…", year = … }}, got {raw!r}'
        )
    if isinstance(raw, list) and len(raw) in (2, 3):
        season, title, *rest = raw
        note = rest[0] if rest else ""
        if isinstance(season, int) and isinstance(title, str) and isinstance(note, str):
            return Ep(season, title, note)
    raise ShowFileError(
        f'{where}: expected [season, "title", "note"?] or {{ film = "key" }}, got {raw!r}'
    )


def parse_show(data: dict[str, Any], slug: str, source: Path | None = None) -> Show:
    name = str(source or slug)
    if not KEY_RE.match(slug):
        raise ShowFileError(f"{name}: file name must be lowercase letters, digits, - or _")
    show = data.get("show")
    if not isinstance(show, dict):
        raise ShowFileError(f"{name}: missing [show] table")
    w = f"{name} [show]"
    title = _req(show, "title", str, w)
    movies = _opt(show, "movies", bool, False, w)
    imdb = _opt(show, "imdb", str, "", w)
    if imdb and not IMDB_RE.match(imdb):
        raise ShowFileError(f"{w}: imdb must look like 'tt0092455', got {imdb!r}")

    colors_raw = _opt(show, "colors", dict, {}, w)
    defaults = dict(zip(("top", "bottom", "accent", "text"), DEFAULT_COLORS, strict=True))
    colors = tuple(str(colors_raw.get(k, v)) for k, v in defaults.items())
    for c in colors:
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", c):
            raise ShowFileError(f"{w}: colors must be #rrggbb, got {c!r}")

    films: dict[str, Film] = {}
    for fkey, f in _opt(data, "films", dict, {}, name).items():
        fw = f"{name} [films.{fkey}]"
        if not isinstance(f, dict):
            raise ShowFileError(f"{fw}: must be a table")
        films[fkey] = _film(f, fw)

    playlists: dict[str, Playlist] = {}
    for i, p in enumerate(_opt(data, "playlists", list, [], name), 1):
        pw = f"{name} playlist #{i}"
        if not isinstance(p, dict):
            raise ShowFileError(f"{pw}: must be a [[playlists]] table")
        key = _req(p, "key", str, pw)
        pw = f"{name} playlist '{key}'"
        if not KEY_RE.match(key):
            raise ShowFileError(f"{pw}: key must be lowercase letters, digits, - or _")
        if key in playlists:
            raise ShowFileError(f"{pw}: duplicate key")
        field_name = "films" if movies else "episodes"
        rule = None
        if "rule" in p:
            if field_name in p:
                raise ShowFileError(f"{pw}: has both 'rule' and '{field_name}': pick one")
            if movies:
                raise ShowFileError(f"{pw}: a movies file can't have a rule playlist yet")
            rule = _rule(p["rule"], pw)
            episodes: tuple[Ep, ...] = ()
        else:
            raw_eps = _req(p, field_name, list, pw)
            if not raw_eps:
                raise ShowFileError(f"{pw}: {field_name} is empty")
            episodes = tuple(
                _entry(e, f"{pw} entry {n}", films, movies) for n, e in enumerate(raw_eps, 1)
            )
        poster_from = _opt(p, "poster_from", str, "", pw)
        by_name = {norm(films[e.film].name): e.film for e in episodes if e.film}
        if poster_from not in films and norm(poster_from) in by_name:
            poster_from = by_name[norm(poster_from)]  # a film's name: use its key
        playlists[key] = Playlist(
            key=key,
            name=_req(p, "name", str, pw),
            description=_opt(p, "description", str, "", pw) or (rule.describe() if rule else ""),
            episodes=episodes,
            poster_from=poster_from,
            rule=rule,
        )
    if not playlists:
        raise ShowFileError(f"{name}: no [[playlists]] defined")

    return Show(
        slug=slug,
        title=title,
        label=_opt(show, "label", str, title, w),
        prefix=_opt(show, "prefix", str, f"{title}: ", w),
        playlists=playlists,
        films=films,
        episode_minutes=_opt(show, "episode_minutes", int, 44, w),
        long_episodes=frozenset(norm(t) for t in _opt(show, "long_episodes", list, [], w)),
        colors=(colors[0], colors[1], colors[2], colors[3]),
        source=source,
        movies=movies,
        imdb=imdb,
    )


def load_show(path: Path) -> Show:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ShowFileError(f"{path}: invalid TOML: {exc}") from exc
    return parse_show(data, path.stem, path)


BUILTIN_DIR = Path(__file__).parent / "shows"


def discover(user_dir: Path | None) -> tuple[dict[str, Show], list[str]]:
    """All shows: built-in first, then the user's folder (which can override by name).

    Returns (shows, errors). A broken file is reported, not fatal, so one bad
    show file doesn't take down the whole CLI.
    """
    shows: dict[str, Show] = {}
    errors: list[str] = []
    dirs = [BUILTIN_DIR] + ([user_dir] if user_dir and user_dir.is_dir() else [])
    for d in dirs:
        for path in sorted(d.glob("*.toml")):
            try:
                shows[path.stem] = load_show(path)
            except ShowFileError as exc:
                errors.append(str(exc))
    if any(p.rule for s in shows.values() for p in s.playlists.values()):
        from plexlists import imdb

        shows = imdb.resolve_all(shows)
    return shows, errors
