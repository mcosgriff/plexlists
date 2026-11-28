"""Plex operations shared by the CLI and the TUI: match, build, remove.

Nothing in here prints. Functions return results that the front end renders.
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from plexlists import config
from plexlists.matching import Library
from plexlists.models import Ep, Rule, Show, keep_per_season
from plexlists.sync import (
    file_hash,
    find_films,
    find_image,
    find_show,
    order_collection,
    sync_artwork,
    sync_collection,
    sync_playlist,
)


class EntryStatus(StrEnum):
    matched = "matched"
    missing = "missing"  # an episode that isn't in Plex (or is ambiguous)
    no_film = "no_film"  # a film that isn't in any movie library: skipped, not an error


@dataclass
class EntryResult:
    ep: Ep
    items: list[Any]
    suggestions: list[str] = field(default_factory=list)

    @property
    def status(self) -> EntryStatus:
        if self.items:
            return EntryStatus.matched
        return EntryStatus.no_film if self.ep.film else EntryStatus.missing


@dataclass
class MatchResult:
    key: str
    entries: list[EntryResult]

    @property
    def items(self) -> list[Any]:
        """Matched Plex items in order, without duplicates (a combined two-parter can
        satisfy two entries)."""
        seen: set[Any] = set()
        out = []
        for r in self.entries:
            for item in r.items:
                if item.ratingKey not in seen:
                    seen.add(item.ratingKey)
                    out.append(item)
        return out

    @property
    def episode_items(self) -> list[Any]:
        """Like `items`, without films: what can go in a collection in the show's library."""
        seen: set[Any] = set()
        out = []
        for r in self.entries:
            for item in [] if r.ep.film else r.items:
                if item.ratingKey not in seen:
                    seen.add(item.ratingKey)
                    out.append(item)
        return out

    @property
    def missing(self) -> list[EntryResult]:
        return [r for r in self.entries if r.status == EntryStatus.missing]

    @property
    def films_skipped(self) -> list[EntryResult]:
        return [r for r in self.entries if r.status == EntryStatus.no_film]


@dataclass
class ApplyResult:
    action: str  # "created", "updated (+1)", "unchanged", "would create", …
    artwork: list[str] = field(default_factory=list)
    artwork_error: str | None = None
    skipped: str | None = None  # why nothing was done, if so


@dataclass(frozen=True)
class PlaylistTimes:
    """When Plex says a playlist was created and last changed (server-local time)."""

    created: datetime | None
    updated: datetime | None


def _stamp(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value.replace(microsecond=0)
    with contextlib.suppress(TypeError, ValueError):
        return datetime.fromisoformat(value)
    return None


def cached_playlist_times(server_id: str) -> dict[str, PlaylistTimes] | None:
    """Playlist times as of the last connection to this server, or None if never seen."""
    saved = config.read_json(config.playlists_state_file()).get(server_id)
    if not isinstance(saved, dict):
        return None
    return {
        name: PlaylistTimes(_stamp(t.get("created")), _stamp(t.get("updated")))
        for name, t in saved.items()
        if isinstance(t, dict)
    }


class ShowNotFoundError(LookupError):
    pass


def _with_rename(action: str, renamed: str | None, dry_run: bool) -> str:
    """'updated (+1)' -> "renamed from 'Old', updated (+1)"."""
    if renamed is None:
        return action
    rename = f"{'would rename' if dry_run else 'renamed'} from '{renamed}'"
    return rename if action == "unchanged" else f"{rename}, {action}"


def _owned(show: Show, entries: list[EntryResult], top: int) -> list[EntryResult]:
    """A film rule's entries cover all of IMDb: keep the films Plex has, and with `top`,
    only the best-rated that many of them, still in the rule's order."""
    owned = [r for r in entries if r.items]
    if top:

        def score(r: EntryResult) -> tuple[float, int]:
            film = show.films[r.ep.film or ""]
            return (-film.rating, -film.votes)

        best = {id(r) for r in sorted(owned, key=score)[:top]}
        owned = [r for r in owned if id(r) in best]
    return owned


def _owned_episodes(entries: list[EntryResult], rule: Rule) -> list[EntryResult]:
    """An `owned` episode rule's entries hold every episode that qualifies: keep the ones
    Plex has, then the best `per_season` of each season and the best `top` overall,
    still in the rule's order."""
    owned = [r for r in entries if r.items]
    ranked = sorted(owned, key=lambda r: (-r.ep.rating, -r.ep.votes))
    if rule.per_season:
        ranked = keep_per_season(ranked, rule.per_season, lambda r: r.ep.season)
    if rule.top:
        ranked = ranked[: rule.top]
    best = {id(r) for r in ranked}
    return [r for r in owned if id(r) in best]


def _image_url(item: Any, attr: str) -> str | None:
    """A Plex item's thumbUrl/artUrl, falling back to the other one."""
    other = "thumbUrl" if attr == "artUrl" else "artUrl"
    return getattr(item, attr, None) or getattr(item, other, None)


class Session:
    """A connected Plex server plus per-show caches of its episodes.

    `owner` names the managed or shared user whose playlists these are (None: yours),
    so the Plex IDs plexlists remembers for each user's playlists don't mix.
    """

    def __init__(self, plex: Any, owner: str | None = None) -> None:
        self.plex = plex
        self.owner = owner
        self._libraries: dict[tuple[str, str], Library] = {}
        self._show_objs: dict[tuple[str, str], Any] = {}  # None for a movies file
        self._film_sections: dict[tuple[str, str], dict[Any, Any]] = {}  # ratingKey -> section
        self._imdb: dict[Any, dict[str, Any]] = {}  # movie library -> IMDb ID -> movie

    @property
    def server_name(self) -> str:
        return str(getattr(self.plex, "friendlyName", "Plex"))

    def library(self, show: Show, title: str | None = None) -> Library:
        title = title or show.title
        cache_key = (show.slug, title)
        if cache_key not in self._libraries:
            show_obj = None if show.movies else find_show(self.plex, title)
            if show_obj is None and not show.movies:
                raise ShowNotFoundError(f"Couldn't find '{title}' in any TV library.")
            found = find_films(self.plex, show.films, self._imdb) if show.films else {}
            if show.movies and not found:
                raise ShowNotFoundError(f"None of {show.title}'s films are in a movie library.")
            films = {k: m for k, (m, _) in found.items()}
            episodes = show_obj.episodes(params={"includeGuids": 1}) if show_obj is not None else []
            self._libraries[cache_key] = Library(episodes, films)
            self._show_objs[cache_key] = show_obj
            self._film_sections[cache_key] = {m.ratingKey: sec for m, sec in found.values()}
        return self._libraries[cache_key]

    def forget(self, show: Show | None = None) -> None:
        """Drop cached episode lists (e.g. after adding episodes to Plex)."""
        self._imdb.clear()  # films may have been added too
        if show is None:
            self._libraries.clear()
            self._show_objs.clear()
            self._film_sections.clear()
        else:
            self._libraries = {k: v for k, v in self._libraries.items() if k[0] != show.slug}
            self._show_objs = {k: v for k, v in self._show_objs.items() if k[0] != show.slug}
            self._film_sections = {
                k: v for k, v in self._film_sections.items() if k[0] != show.slug
            }

    def match(self, show: Show, key: str, title: str | None = None) -> MatchResult:
        lib = self.library(show, title)
        playlist = show.playlists[key]
        entries = []
        for ep in playlist.episodes:
            items = lib.match(ep)
            sugg = lib.suggest(ep) if not items and not ep.film else []
            entries.append(EntryResult(ep, items, sugg))
        if playlist.rule and playlist.rule.films:
            entries = _owned(show, entries, playlist.rule.top)
        elif playlist.rule and playlist.rule.owned:
            entries = _owned_episodes(entries, playlist.rule)
        return MatchResult(key, entries)

    def backdrop(self, show: Show, key: str, title: str | None = None) -> bytes | None:
        """Artwork from Plex to put behind a generated poster, or None if there isn't any.

        Uses the playlist's `poster_from` (an episode title, a film key or "show"),
        otherwise the still of the first episode Plex has, otherwise the show's art.
        A movies file uses the first film Plex has.
        """
        lib = self.library(show, title)
        show_obj = self._show_objs[(show.slug, title or show.title)]
        p = show.playlists[key]
        source: list[Any] = []
        if p.poster_from in show.films:
            source = [lib.films.get(p.poster_from)]
        elif p.poster_from and p.poster_from != "show":
            source = lib.match(Ep(None, p.poster_from))
        elif not p.poster_from:
            wanted = [e for e in p.episodes if bool(e.film) == show.movies]
            source = next((m for e in wanted if (m := lib.match(e))), [])
        film = p.poster_from in show.films or (show.movies and not p.poster_from)
        urls = [_image_url(i, "artUrl" if film else "thumbUrl") for i in source if i is not None]
        if show_obj is not None:
            urls += [_image_url(show_obj, "artUrl"), _image_url(show_obj, "thumbUrl")]
        url = next((u for u in urls if u), None)
        if url is None:
            return None
        resp = self.plex._session.get(url, timeout=30)
        resp.raise_for_status()
        return resp.content

    # ------------------------------------------------------------ remembered IDs
    #
    # Each playlist or collection plexlists builds is remembered by its Plex ID, so
    # it's still found after its name changes in the show file (and is renamed in
    # place), and so `prune` knows which ones plexlists made.

    def _id_prefix(self, show: Show, collection: bool = False) -> str:
        scope = "collections" if collection else f"playlists@{self.owner or ''}"
        return f"{self.plex.machineIdentifier}/{scope}/{show.slug}/"

    def _remember(self, show: Show, key: str, obj: Any, collection: bool = False) -> None:
        ids = config.read_json(config.ids_state_file())
        id_key = self._id_prefix(show, collection) + key
        if ids.get(id_key) != str(obj.ratingKey):
            ids[id_key] = str(obj.ratingKey)
            config.write_json(config.ids_state_file(), ids)

    def _forget_ids(self, show: Show, keys: list[str], collection: bool = False) -> None:
        ids = config.read_json(config.ids_state_file())
        prefix = self._id_prefix(show, collection)
        if any(ids.pop(prefix + k, None) is not None for k in keys):
            config.write_json(config.ids_state_file(), ids)

    def _lookup(
        self, show: Show, key: str, found: dict[str, Any], collection: bool = False
    ) -> Any | None:
        """The playlist (or collection) for a key: the one plexlists made, by its Plex ID,
        else the one with the playlist's name."""
        rk = config.read_json(config.ids_state_file()).get(self._id_prefix(show, collection) + key)
        if rk is not None:
            for obj in found.values():
                if str(obj.ratingKey) == rk:
                    return obj
        return found.get(show.plex_name(key))

    def _rename(self, obj: Any, name: str, found: dict[str, Any], dry_run: bool) -> str | None:
        """Give a playlist or collection its new name. Returns the old name, if it changed."""
        old = obj.title
        if old == name:
            return None
        if not dry_run:
            obj.editTitle(name)
            found.pop(old, None)
            found[name] = obj
        return old

    def existing_playlists(self) -> dict[str, Any]:
        found: dict[str, Any] = {}
        for pl in self.plex.playlists(playlistType="video"):
            found.setdefault(pl.title, pl)
        return found

    def playlist_times(self) -> dict[str, PlaylistTimes]:
        """Created/updated times of every video playlist, by name, straight from Plex.

        Plex is the record of these; they're also saved per server so the TUI can
        show them before it connects.
        """
        times = {
            name: PlaylistTimes(
                _stamp(getattr(pl, "addedAt", None)), _stamp(getattr(pl, "updatedAt", None))
            )
            for name, pl in self.existing_playlists().items()
        }
        state = config.read_json(config.playlists_state_file())
        state[str(self.plex.machineIdentifier)] = {
            name: {k: v.isoformat() if v else None for k, v in vars(t).items()}
            for name, t in times.items()
        }
        config.write_json(config.playlists_state_file(), state)
        return times

    def apply(
        self,
        show: Show,
        result: MatchResult,
        *,
        dry_run: bool = False,
        artwork: bool = True,
        force_artwork: bool = False,
        posters_dir: Path | None = None,
        existing: dict[str, Any] | None = None,
    ) -> ApplyResult:
        """Create the playlist or update it in place, then sync its artwork."""
        key = result.key
        name, description = show.plex_name(key), show.playlists[key].description
        if existing is None:
            existing = self.existing_playlists()
        pl = self._lookup(show, key, existing)
        if pl is not None and pl.smart:
            return ApplyResult(
                "skipped",
                skipped="a smart playlist with this name exists. Rename or delete it in Plex.",
            )
        items = result.items
        if not items:
            return ApplyResult(
                "skipped", skipped=show.playlists[key].unresolved or "nothing matched"
            )

        if pl is None:
            action = "would create" if dry_run else "created"
            if not dry_run:
                pl = self.plex.createPlaylist(name, items=items)
                existing[name] = pl
        else:
            renamed = self._rename(pl, name, existing, dry_run)
            action = _with_rename(sync_playlist(self.plex, pl, items, dry_run), renamed, dry_run)
        if pl is not None and not dry_run:
            self._remember(show, key, pl)
            if (pl.summary or "") != description:
                with contextlib.suppress(Exception):
                    pl.editSummary(description)

        out = ApplyResult(action)
        if artwork:
            folder = posters_dir or config.posters_dir(show.slug)
            state = config.read_json(config.artwork_state_file())
            try:
                out.artwork = sync_artwork(
                    self.plex, pl, key, folder, state, force_artwork, dry_run
                )
            except Exception as exc:
                out.artwork_error = f"{type(exc).__name__}: {exc}"
            if not dry_run:
                config.write_json(config.artwork_state_file(), state)
        return out

    def collection_section(self, show: Show, title: str | None = None) -> Any:
        """The library a show's collections live in: the show's own, or for a movies file
        the movie library holding most of its films."""
        self.library(show, title)
        cache_key = (show.slug, title or show.title)
        show_obj = self._show_objs[cache_key]
        if show_obj is not None:
            return show_obj.section()
        sections = list(self._film_sections[cache_key].values())
        return max(sections, key=lambda sec: sum(s is sec for s in sections))

    def collections(self, show: Show, title: str | None = None) -> dict[str, Any]:
        """Collections in the show's library, by name."""
        section = self.collection_section(show, title)
        found: dict[str, Any] = {}
        for col in section.collections():
            found.setdefault(col.title, col)
        return found

    def apply_collection(
        self,
        show: Show,
        result: MatchResult,
        *,
        title: str | None = None,
        dry_run: bool = False,
        artwork: bool = True,
        force_artwork: bool = False,
        posters_dir: Path | None = None,
    ) -> ApplyResult:
        """Like `apply`, but as a collection in the show's library, which every user of the
        server sees. A collection lives in one library, so films are left out, or for a
        movies file, films in a different movie library from the rest."""
        key = result.key
        name, description = show.plex_name(key), show.playlists[key].description
        cols = self.collections(show, title)
        col = self._lookup(show, key, cols, collection=True)
        if col is not None and col.smart:
            return ApplyResult(
                "skipped",
                skipped="a smart collection with this name exists. Rename or delete it in Plex.",
            )
        section = self.collection_section(show, title)
        if show.movies:
            where = self._film_sections[(show.slug, title or show.title)]
            items = [i for i in result.items if where.get(i.ratingKey) is section]
        else:
            items = result.episode_items
        if not items:
            return ApplyResult(
                "skipped", skipped=show.playlists[key].unresolved or "nothing matched"
            )

        if col is None:
            action = "would create" if dry_run else "created"
            if not dry_run:
                col = section.createCollection(name, items=items)
                order_collection(col, items)
        else:
            renamed = self._rename(col, name, cols, dry_run)
            action = _with_rename(sync_collection(col, items, dry_run), renamed, dry_run)
        if col is not None and not dry_run:
            self._remember(show, key, col, collection=True)
            if (col.summary or "") != description:
                with contextlib.suppress(Exception):
                    col.editSummary(description)

        out = ApplyResult(action)
        if artwork:
            folder = posters_dir or config.posters_dir(show.slug)
            state = config.read_json(config.artwork_state_file())
            try:
                out.artwork = sync_artwork(
                    self.plex, col, key, folder, state, force_artwork, dry_run
                )
            except Exception as exc:
                out.artwork_error = f"{type(exc).__name__}: {exc}"
            if not dry_run:
                config.write_json(config.artwork_state_file(), state)
        return out

    def pull_artwork(
        self,
        show: Show,
        key: str,
        folder: Path,
        *,
        force: bool = False,
        existing: dict[str, Any] | None = None,
    ) -> list[str]:
        """Save the poster and art a playlist has in Plex into the posters folder.

        Only artwork someone chose is saved: Plex's automatic collage isn't. What's
        saved is recorded as already uploaded, so `build` doesn't send it straight back.
        """
        from plexlists.posters import save_image

        if existing is None:
            existing = self.existing_playlists()
        pl = self._lookup(show, key, existing)
        if pl is None:
            return ["not in Plex"]
        thumb = getattr(pl, "thumb", None)
        if thumb == getattr(pl, "composite", None):
            thumb = None  # the automatic collage of episode stills
        state = config.read_json(config.artwork_state_file())
        done = []
        for kind, stem, path in (("poster", key, thumb), ("art", f"{key}-art", pl.art)):
            if not path:
                continue
            if (old := find_image(folder, stem)) and not force:
                done.append(f"{kind} skipped ({old.name} exists)")
                continue
            resp = self.plex._session.get(self.plex.url(path, includeToken=True), timeout=30)
            resp.raise_for_status()
            dest = folder / f"{stem}.jpg"
            save_image(resp.content, dest)
            state[f"{self.plex.machineIdentifier}/{pl.ratingKey}/{kind}"] = file_hash(dest)
            done.append(f"{kind} saved ({dest.name})")
        config.write_json(config.artwork_state_file(), state)
        return done or ["no custom artwork in Plex"]

    def find_playlists(self, show: Show, keys: list[str]) -> list[tuple[str, Any]]:
        """(key, playlist) for each of these keys that has a playlist in Plex."""
        found: dict[str, Any] = {}
        for pl in self.plex.playlists():
            found.setdefault(pl.title, pl)
        return [(k, pl) for k in keys if (pl := self._lookup(show, k, found)) is not None]

    def find_collections(
        self, show: Show, keys: list[str], title: str | None = None
    ) -> list[tuple[str, Any]]:
        """(key, collection) for each of these keys that has a collection in Plex."""
        cols = self.collections(show, title)
        return [
            (k, col)
            for k in keys
            if (col := self._lookup(show, k, cols, collection=True)) is not None
        ]

    def orphans(
        self, show: Show, *, collection: bool = False, title: str | None = None
    ) -> list[tuple[str, Any]]:
        """(key, playlist) for each playlist plexlists built for this show whose key is no
        longer in the show file. Only playlists it remembers building count, so ones you
        made yourself never do. With `collection`, collections in the show's library."""
        ids = config.read_json(config.ids_state_file())
        prefix = self._id_prefix(show, collection)
        gone = {
            id_key.removeprefix(prefix): rk
            for id_key, rk in ids.items()
            if id_key.startswith(prefix) and id_key.removeprefix(prefix) not in show.playlists
        }
        if not gone:
            return []
        found = self.collections(show, title) if collection else self.existing_playlists()
        by_id = {str(obj.ratingKey): obj for obj in found.values()}
        # Already deleted in Plex: nothing to prune, so stop remembering them.
        self._forget_ids(show, [k for k, rk in gone.items() if rk not in by_id], collection)
        return [(k, by_id[rk]) for k, rk in gone.items() if rk in by_id]

    def delete(self, show: Show, key: str, obj: Any, collection: bool = False) -> None:
        """Delete a playlist or collection from Plex, and forget its ID."""
        obj.delete()
        self._forget_ids(show, [key], collection)
