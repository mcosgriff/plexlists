"""A tiny in-memory stand-in for the parts of plexapi that plexlists uses."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from plexlists.titles import norm


@dataclass(frozen=True)
class Guid:
    id: str  # "imdb://tt0319343"


@dataclass
class Item:
    ratingKey: int  # noqa: N815
    title: str
    seasonNumber: int | None = None  # noqa: N815
    index: int = 0
    year: int | None = None
    playlistItemID: int | None = None  # noqa: N815
    thumbUrl: str | None = None  # noqa: N815
    artUrl: str | None = None  # noqa: N815
    originallyAvailableAt: datetime | None = None  # noqa: N815
    duration: int | None = None  # milliseconds
    isPlayed: bool = False  # noqa: N815
    summary: str = ""
    guids: list[Guid] = field(default_factory=list)


class FakePlaylist:
    def __init__(self, server: FakeServer, rating_key: int, title: str, items: list[Item]):
        self.server = server
        self.ratingKey = rating_key
        self.title = title
        self.key = f"/playlists/{rating_key}"
        self.smart = False
        self.summary = ""
        self.entries: list[tuple[int, Item]] = []
        self.addedAt = self.updatedAt = datetime(2026, 10, 3, 21, 14, 5)
        self.composite = self.thumb = f"/playlists/{rating_key}/composite/1"
        self.art: str | None = None
        self.posters: list[str] = []
        self.arts: list[str] = []
        self.addItems(items)

    @property
    def leafCount(self) -> int:  # noqa: N802
        return len(self.entries)

    def keys(self) -> list[int]:
        return [i.ratingKey for _, i in self.entries]

    def addItems(self, items: list[Item]) -> None:  # noqa: N802
        for i in items:
            self.server.next_pid += 1
            self.entries.append((self.server.next_pid, i))

    def editSummary(self, text: str) -> None:  # noqa: N802
        self.summary = text

    def editTitle(self, title: str) -> None:  # noqa: N802
        self.title = title

    def uploadPoster(self, filepath: str) -> None:  # noqa: N802
        self.posters.append(filepath)

    def uploadArt(self, filepath: str) -> None:  # noqa: N802
        self.arts.append(filepath)

    def delete(self) -> None:
        self.server.pls.remove(self)


class FakeCollection:
    def __init__(self, section: Section, rating_key: int, title: str, items: list[Item]) -> None:
        self.section = section
        self.ratingKey = rating_key
        self.title = title
        self.smart = False
        self.summary = ""
        self.sort = "release"
        self.entries = list(items)
        self.posters: list[str] = []
        self.arts: list[str] = []

    @property
    def childCount(self) -> int:  # noqa: N802
        return len(self.entries)

    def keys(self) -> list[int]:
        return [i.ratingKey for i in self.items()]

    def items(self) -> list[Item]:
        if self.sort == "custom":
            return list(self.entries)
        return sorted(self.entries, key=lambda i: (i.seasonNumber or 0, i.index))

    def addItems(self, items: list[Item]) -> None:  # noqa: N802
        self.entries += items

    def removeItems(self, items: list[Item]) -> None:  # noqa: N802
        gone = {i.ratingKey for i in items}
        self.entries = [i for i in self.entries if i.ratingKey not in gone]

    def sortUpdate(self, sort: str) -> None:  # noqa: N802
        self.sort = sort

    def moveItem(self, item: Item, after: Item | None = None) -> None:  # noqa: N802
        self.entries.remove(item)
        self.entries.insert(self.entries.index(after) + 1 if after else 0, item)

    def editSummary(self, text: str) -> None:  # noqa: N802
        self.summary = text

    def editTitle(self, title: str) -> None:  # noqa: N802
        self.title = title

    def uploadPoster(self, filepath: str) -> None:  # noqa: N802
        self.posters.append(filepath)

    def uploadArt(self, filepath: str) -> None:  # noqa: N802
        self.arts.append(filepath)

    def delete(self) -> None:
        self.section.colls.remove(self)


@dataclass
class Section:
    type: str
    items: list[Any]
    colls: list[FakeCollection] = field(default_factory=list)
    all_calls: int = 0  # how many times every item was listed

    def search(self, title: str) -> list[Any]:
        return [i for i in self.items if norm(title) in norm(i.title)]

    def all(self, **_: Any) -> list[Any]:
        self.all_calls += 1
        return list(self.items)

    def collections(self) -> list[FakeCollection]:
        return list(self.colls)

    def createCollection(self, title: str, items: list[Item]) -> FakeCollection:  # noqa: N802
        col = FakeCollection(self, 5000 + len(self.colls), title, items)
        self.colls.append(col)
        return col


@dataclass
class FakeShow:
    title: str
    eps: list[Item]
    artUrl: str | None = None  # noqa: N815
    library_section: Section | None = None
    guids: list[Guid] = field(default_factory=list)

    def section(self) -> Section | None:
        return self.library_section

    def episodes(self, **_: Any) -> list[Item]:
        return self.eps


@dataclass
class _Library:
    secs: list[Section]

    def sections(self) -> list[Section]:
        return self.secs


class _Response:
    def __init__(self, content: bytes) -> None:
        self.content = content

    def raise_for_status(self) -> None:
        pass


class _Session:
    delete, put = "DELETE", "PUT"

    def __init__(self) -> None:
        self.images: dict[str, bytes] = {}  # url -> image bytes
        self.fetched: list[str] = []

    def get(self, url: str, timeout: int = 0) -> _Response:
        self.fetched.append(url)
        return _Response(self.images[url])


@dataclass
class FakeServer:
    show: FakeShow
    movies: list[Item] = field(default_factory=list)
    machineIdentifier: str = "machine-1"  # noqa: N815
    friendlyName: str = "TestServer"  # noqa: N815
    _baseurl: str = "https://test.plex.direct:32400"

    def __post_init__(self) -> None:
        self.library = _Library([Section("show", [self.show]), Section("movie", self.movies)])
        self.show.library_section = self.library.secs[0]
        self.pls: list[FakePlaylist] = []
        self.next_pid = 0
        self.next_rk = 1000
        self._session = _Session()

    def url(self, path: str, includeToken: bool = False) -> str:  # noqa: N803
        return path

    def playlists(self, **_: Any) -> list[FakePlaylist]:
        return list(self.pls)

    def createPlaylist(self, title: str, items: list[Item]) -> FakePlaylist:  # noqa: N802
        self.next_rk += 1
        pl = FakePlaylist(self, self.next_rk, title, items)
        self.pls.append(pl)
        return pl

    def _pl(self, path: str) -> FakePlaylist:
        return next(p for p in self.pls if path.startswith(p.key + "/"))

    def fetchItems(self, path: str) -> list[Item]:  # noqa: N802
        return [
            Item(i.ratingKey, i.title, i.seasonNumber, i.index, playlistItemID=pid)
            for pid, i in self._pl(path).entries
        ]

    def query(self, path: str, method: str) -> None:
        pl = self._pl(path)
        parts = path.split("?")[0].split("/")
        pid = int(parts[4])
        if method == "DELETE":
            pl.entries = [e for e in pl.entries if e[0] != pid]
        elif parts[-1] == "move":
            entry = next(e for e in pl.entries if e[0] == pid)
            pl.entries.remove(entry)
            after = int(path.split("after=")[1]) if "after=" in path else None
            idx = (
                0
                if after is None
                else next(n for n, e in enumerate(pl.entries) if e[0] == after) + 1
            )
            pl.entries.insert(idx, entry)


def buildable(show: Any) -> list[str]:
    """Keys of the playlists that have entries. Rule playlists have none without IMDb data."""
    return [k for k, p in show.playlists.items() if p.episodes]
