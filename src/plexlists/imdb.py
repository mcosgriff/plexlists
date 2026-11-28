"""IMDb's public datasets, kept as a small local database for playlists built by rules.

IMDb publishes its title data as daily files at https://datasets.imdbws.com/ (for
personal, non-commercial use). `update` downloads three of them, keeps only the
titles that have ratings, and writes <config dir>/imdb.sqlite:

    titles    id, type, title, year, minutes, genres, rating, votes
    episodes  id, parent (the series' id), season, episode

IDs are stored as integers: tt0092455 -> 92455. The downloads are deleted once the
database is built; it's around 200 MB, and building it takes under a minute.
"""

from __future__ import annotations

import contextlib
import gzip
import shutil
import sqlite3
import time
import urllib.request
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

from plexlists import config
from plexlists.models import Ep, Film, Rule, Show, keep_per_season

BASE_URL = "https://datasets.imdbws.com/"
FILES = ("title.ratings", "title.basics", "title.episode")
# Title types worth keeping: films, specials, and series with their episodes.
KEEP_TYPES = frozenset(
    {"movie", "tvMovie", "tvSpecial", "video", "tvSeries", "tvMiniSeries", "tvEpisode"}
)
SERIES_TYPES = ("tvSeries", "tvMiniSeries")
MAX_AGE_DAYS = 7

Progress = Callable[[str, int, int], None]  # (what, done, total); total 0 = unknown


class ImdbError(RuntimeError):
    pass


def db_file() -> Path:
    return config.app_dir() / "imdb.sqlite"


def tid(imdb: str) -> int:
    """'tt0092455' -> 92455."""
    return int(imdb.removeprefix("tt"))


def tconst(n: int) -> str:
    """92455 -> 'tt0092455'."""
    return f"tt{n:07d}"


# ------------------------------------------------------------------- download


def download(name: str, folder: Path, progress: Progress | None = None) -> Path:
    """Fetch <name>.tsv.gz from IMDb into `folder`, replacing any earlier copy."""
    dest = folder / f"{name}.tsv.gz"
    part = dest.with_suffix(".gz.part")
    req = urllib.request.Request(BASE_URL + dest.name, headers={"User-Agent": "plexlists"})
    with urllib.request.urlopen(req, timeout=60) as resp, part.open("wb") as out:
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        while chunk := resp.read(1 << 20):
            out.write(chunk)
            done += len(chunk)
            if progress:
                progress(f"Downloading {dest.name}", done, total)
    part.replace(dest)
    return dest


def _rows(path: Path) -> Iterator[list[str]]:
    """The rows of a gzipped IMDb TSV file, without its header. '\\N' means no value."""
    with gzip.open(path, "rt", encoding="utf-8", newline="\n") as f:
        next(f, None)
        for line in f:
            yield line.rstrip("\n").split("\t")


def _int(v: str) -> int | None:
    return None if v == r"\N" else int(v)


def build(ratings: Path, basics: Path, episodes: Path, dest: Path) -> None:
    """Write the database from the three downloaded files, then swap it into place."""
    rated: dict[int, tuple[float, int]] = {}
    for t, rating, votes in _rows(ratings):
        rated[tid(t)] = (float(rating), int(votes))

    tmp = dest.with_suffix(".sqlite.part")
    tmp.unlink(missing_ok=True)
    db = sqlite3.connect(tmp)
    try:
        db.executescript(
            """
            CREATE TABLE titles (id INTEGER PRIMARY KEY, type TEXT NOT NULL, title TEXT NOT NULL,
                year INTEGER, minutes INTEGER, genres TEXT NOT NULL,
                rating REAL NOT NULL, votes INTEGER NOT NULL);
            CREATE TABLE episodes (id INTEGER PRIMARY KEY, parent INTEGER NOT NULL,
                season INTEGER, episode INTEGER);
            CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
            """
        )
        titles = (
            (n, kind, title, _int(year), _int(minutes), "" if genres == r"\N" else genres, *r)
            for t, kind, title, _orig, adult, year, _end, minutes, genres in _rows(basics)
            if kind in KEEP_TYPES and adult != "1" and (r := rated.get(n := tid(t)))
        )
        db.executemany("INSERT INTO titles VALUES (?, ?, ?, ?, ?, ?, ?, ?)", titles)
        eps = (
            (n, tid(parent), _int(season), _int(number))
            for t, parent, season, number in _rows(episodes)
            if (n := tid(t)) in rated
        )
        db.executemany("INSERT INTO episodes VALUES (?, ?, ?, ?)", eps)
        db.executescript(
            """
            CREATE INDEX episodes_parent ON episodes (parent);
            CREATE INDEX titles_title ON titles (title);
            CREATE INDEX titles_votes ON titles (type, votes);
            """
        )
        db.execute("INSERT INTO meta VALUES ('built', ?)", (datetime.now(UTC).isoformat(),))
        db.commit()
    finally:
        db.close()
    tmp.replace(dest)


def age_days(path: Path | None = None) -> float | None:
    """How old the database is, in days, or None if there isn't one."""
    p = path or db_file()
    with contextlib.suppress(FileNotFoundError):
        return (time.time() - p.stat().st_mtime) / 86400
    return None


def update(
    *, force: bool = False, max_age: float = MAX_AGE_DAYS, progress: Progress | None = None
) -> bool:
    """Download IMDb's data and rebuild the database, unless it's newer than `max_age`
    days. Returns whether it was rebuilt."""
    dest = db_file()
    age = age_days(dest)
    if not force and age is not None and age < max_age:
        return False
    folder = config.ensure_private_dir(config.app_dir() / "imdb-download")
    try:
        ratings, basics, episodes = (download(name, folder, progress) for name in FILES)
        if progress:
            progress("Building the database (under a minute)", 0, 0)
        build(ratings, basics, episodes, dest)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    return True


# ---------------------------------------------------------------------- queries


@dataclass(frozen=True)
class Title:
    id: str  # "tt0092455"
    type: str
    title: str
    year: int | None
    minutes: int | None
    genres: tuple[str, ...]
    rating: float
    votes: int
    season: int | None = None  # episodes only
    episode: int | None = None


class Database:
    """Read-only queries against the local database."""

    def __init__(self, path: Path | None = None) -> None:
        p = path or db_file()
        if not p.is_file():
            raise ImdbError("No IMDb data yet: run `plexlists imdb update`.")
        self.path = p
        self.db = sqlite3.connect(f"file:{p}?mode=ro", uri=True)

    def close(self) -> None:
        self.db.close()

    @staticmethod
    def _title(row: tuple) -> Title:
        n, kind, title, year, minutes, genres, rating, votes, *ep = row
        return Title(
            tconst(n),
            kind,
            title,
            year,
            minutes,
            tuple(g for g in genres.split(",") if g),
            rating,
            votes,
            *ep,
        )

    def built(self) -> str | None:
        row = self.db.execute("SELECT value FROM meta WHERE key = 'built'").fetchone()
        return row[0] if row else None

    def title(self, imdb: str) -> Title | None:
        row = self.db.execute("SELECT * FROM titles WHERE id = ?", (tid(imdb),)).fetchone()
        return self._title(row) if row else None

    def find_series(self, title: str) -> Title | None:
        """The series with this exact title; the most-voted one if there are several."""
        row = self.db.execute(
            f"SELECT * FROM titles WHERE title = ? AND type IN {SERIES_TYPES} "
            "ORDER BY votes DESC LIMIT 1",
            (title,),
        ).fetchone()
        return self._title(row) if row else None

    def episodes(self, series: str) -> list[Title]:
        """Every rated episode of a series, in aired order."""
        rows = self.db.execute(
            "SELECT t.*, e.season, e.episode FROM episodes e JOIN titles t ON t.id = e.id "
            "WHERE e.parent = ? ORDER BY e.season, e.episode",
            (tid(series),),
        ).fetchall()
        return [self._title(r) for r in rows]

    def films(
        self,
        types: tuple[str, ...],
        min_votes: int,
        min_rating: float,
        years: tuple[int, int] = (0, 10**4),
        genres: tuple[str, ...] = (),
    ) -> Iterator[Title]:
        """Rated films of these types, most-voted first. `genres` narrows the search;
        check each film's genres exactly afterwards."""
        marks = ",".join("?" * len(types))
        like = "".join(" AND genres LIKE ?" for _ in genres)
        rows = self.db.execute(
            f"SELECT * FROM titles WHERE type IN ({marks}) AND votes >= ? AND rating >= ? "
            f"AND year BETWEEN ? AND ?{like} ORDER BY votes DESC",
            (*types, min_votes, min_rating, *years, *(f"%{g}%" for g in genres)),
        )
        for r in rows:
            yield self._title(r)


def open_db() -> Database | None:
    """The local database, or None if `plexlists imdb update` hasn't been run."""
    try:
        return Database()
    except ImdbError:
        return None


# ------------------------------------------------------------------------ rules


def pick_episodes(episodes: list[Title], rule: Rule) -> list[Title]:
    """The episodes a rule chooses, in the rule's order. Specials (season 0) never count."""
    first, last = rule.seasons or (1, 10**6)
    qualify = [
        e
        for e in episodes
        if e.season
        and first <= e.season <= last
        and e.rating >= rule.min_rating
        and e.votes >= rule.min_votes
    ]
    best = sorted(qualify, key=lambda e: (-e.rating, -e.votes))
    if rule.per_season:
        best = keep_per_season(best, rule.per_season, lambda e: e.season)
    if rule.top:
        best = best[: rule.top]
    if rule.order == "aired":
        best.sort(key=lambda e: (e.season or 0, e.episode or 0))
    return best


def pick_films(db: Database, rule: Rule) -> list[Title]:
    """Every film a rule allows, best-rated first. Which of them you have is up to Plex."""
    first, last = rule.years or (0, 10**4)
    want, avoid = set(rule.genres), set(rule.exclude_genres)
    films = [
        f
        for f in db.films(rule.types, rule.min_votes, rule.min_rating, (first, last), rule.genres)
        if want <= set(f.genres) and not avoid & set(f.genres)
    ]
    return sorted(films, key=lambda f: (-f.rating, -f.votes))


def _film_rules(show: Show, db: Database) -> Show:
    """A movies file with its rule playlists' films filled in, in each rule's order."""
    playlists, films = dict(show.playlists), dict(show.films)
    for k, p in show.playlists.items():
        if p.rule is None:
            continue
        chosen = pick_films(db, p.rule)
        if p.rule.order == "year":
            chosen.sort(key=lambda f: (f.year or 0, f.title))
        for f in chosen:
            films.setdefault(
                f.id,
                Film(
                    f.title,
                    f.title,
                    f.year or 0,
                    f.minutes or 120,
                    f.id,
                    rating=f.rating,
                    votes=f.votes,
                    search_fallback=False,
                ),
            )
        playlists[k] = replace(
            p,
            episodes=tuple(Ep(None, f.title, f"IMDb {f.rating:.1f}", film=f.id) for f in chosen),
            unresolved="" if chosen else "no films on IMDb match the rule",
        )
    return replace(show, playlists=playlists, films=films)


def apply_rules(show: Show, db: Database | None) -> Show:
    """The show with each rule playlist's episodes filled in from IMDb's data. Without
    data, they stay empty and say why in `unresolved`."""
    rules = {k: p for k, p in show.playlists.items() if p.rule}
    if not rules:
        return show
    if db is None:
        return _unresolved(show, "no IMDb data yet: run `plexlists imdb update`")
    if show.movies:
        return _film_rules(show, db)
    series = show.imdb or (s.id if (s := db.find_series(show.title)) else "")
    if not series:
        return _unresolved(show, f"'{show.title}' isn't a series on IMDb: set imdb in [show]")
    playlists = dict(show.playlists)
    episodes = db.episodes(series)
    for k, p in rules.items():
        assert p.rule is not None
        # Picking from what you have happens once Plex is matched (Session.match): until
        # then, every episode that qualifies.
        rule = replace(p.rule, top=0, per_season=0) if p.rule.owned else p.rule
        chosen = pick_episodes(episodes, rule)
        playlists[k] = replace(
            p,
            episodes=tuple(
                Ep(
                    e.season,
                    e.title,
                    f"IMDb {e.rating:.1f}",
                    imdb=e.id,
                    rating=e.rating,
                    votes=e.votes,
                )
                for e in chosen
            ),
            unresolved="" if chosen else "no episodes on IMDb match the rule",
        )
    return replace(show, playlists=playlists)


def _unresolved(show: Show, why: str) -> Show:
    playlists = {k: replace(p, unresolved=why) if p.rule else p for k, p in show.playlists.items()}
    return replace(show, playlists=playlists)


def resolve_all(shows: dict[str, Show]) -> dict[str, Show]:
    """Fill in every rule playlist, opening the database once."""
    db = open_db()
    try:
        return {slug: apply_rules(s, db) for slug, s in shows.items()}
    except sqlite3.Error as exc:
        why = f"couldn't read IMDb data ({exc}): run `plexlists imdb update --force`"
        return {slug: _unresolved(s, why) for slug, s in shows.items()}
    finally:
        if db is not None:
            db.close()
