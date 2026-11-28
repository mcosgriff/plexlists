"""Suggested show files for what's in Plex, from IMDb's data."""

from pathlib import Path

import pytest

from plexlists import imdb, suggest
from plexlists.models import discover, load_show
from plexlists.service import Session
from tests.fakeplex import FakeServer, FakeShow, Guid, Item
from tests.test_cli import invoke

# Films in tests/imdbdata.py: seven horror films with 1000+ votes, six of them from the 80s.
FILMS = {
    "tt0081505": "The Shining",
    "tt0087800": "A Nightmare on Elm Street",
    "tt0084787": "The Thing",
    "tt0093773": "Predator",
    "tt0080761": "Friday the 13th",
    "tt0083907": "The Evil Dead",
    "tt0077651": "Halloween",
    "tt0099999": "Tiny Horror",  # 300 votes: too obscure to count
}


def server(shows: dict) -> FakeServer:
    """A server with TNG (built in), Space Patrol (on IMDb, no show file), a show IMDb
    doesn't know, and the films above."""
    srv = FakeServer(
        FakeShow("Star Trek: The Next Generation", [Item(1, "The Inner Light", 5, 25)]),
        [
            Item(9000 + n, title, guids=[Guid(f"imdb://{tid}")])
            for n, (tid, title) in enumerate(FILMS.items())
        ],
    )
    # Seasons 1 and 2 and the first of season 3: 9 of its 12 episodes.
    patrol = FakeShow(
        "Space Patrol", [Item(100 + n, f"Patrol {n}", (n - 1) // 4 + 1, n) for n in range(1, 10)]
    )
    patrol.guids = [Guid("tmdb://123"), Guid("imdb://tt0100001")]
    srv.library.secs[0].items += [patrol, FakeShow("Home Videos", [])]
    return srv


@pytest.fixture
def few(monkeypatch: pytest.MonkeyPatch) -> None:
    """The test data's handful of films is enough for a playlist."""
    monkeypatch.setattr(suggest, "MIN_FILMS", 5)


def test_suggests_shows_without_a_file(imdb_db: Path, shows, few) -> None:
    found = suggest.suggest(server(shows), imdb.Database(), shows)
    assert found.covered == 1  # TNG
    assert [(s.title, s.why) for s in found.skipped] == [("Home Videos", "not found on IMDb")]
    patrol, picks = found.shows
    assert patrol.slug == "space-patrol"
    assert patrol.playlists == ("Top 10 on IMDb", "Best of Each Season")
    assert "12 rated episodes, 3 seasons" in patrol.detail
    assert picks.slug == "imdb-picks" and picks.movies
    assert picks.playlists == ("Best Rated", "Best of the 1980s", "Best Horror")


def test_suggested_files_load_and_resolve(imdb_db: Path, shows, few, config_dir) -> None:
    srv = server(shows)
    for s in suggest.suggest(srv, imdb.Database(), shows).shows:
        suggest.write(s)
    loaded, errors = discover(config_dir / "shows")
    assert not errors
    patrol = loaded["space-patrol"]
    assert patrol.imdb == "tt0100001" and patrol.episode_minutes == 30
    # Chosen from the episodes Plex has: the file lists every one that qualifies.
    assert len(patrol.playlists["season-best"].episodes) == 12
    session = Session(srv)
    best = session.match(patrol, "season-best")
    assert [r.ep.title for r in best.entries] == ["Patrol 4", "Patrol 8", "Patrol 9"]
    assert not best.missing
    top = session.match(patrol, "top")
    assert len(top.entries) == 9 and not top.missing  # 10 at most, of the 9 you have
    picks = loaded["imdb-picks"]
    assert picks.prefix == "IMDb Picks: "
    horror = {f.title for f in [*picks.playlists["horror"].episodes]}
    assert "Tiny Horror" not in horror and "The Shining" in horror


def test_found_by_title_when_plex_has_no_imdb_id(imdb_db: Path) -> None:
    item = suggest.PlexTitle("Space Patrol", 1990, "")
    found = suggest.suggest_show(imdb.Database(), item, "patrol")
    assert isinstance(found, suggest.Suggestion)
    assert 'imdb = "tt0100001"' in found.text


def test_too_few_episodes_or_films(imdb_db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(suggest, "MIN_EPISODES", 13)
    item = suggest.PlexTitle("Space Patrol", 1990, "tt0100001")
    assert suggest.suggest_show(imdb.Database(), item, "patrol") == suggest.Skipped(
        "Space Patrol", "only 12 rated episodes on IMDb"
    )
    films = [suggest.PlexTitle(t, None, i) for i, t in FILMS.items()]
    assert suggest.suggest_movies(imdb.Database(), films, {}) is None  # 7, fewer than 10


def test_never_replaces_a_file(imdb_db: Path, shows, few, config_dir) -> None:
    (config_dir / "shows").mkdir(parents=True)
    (config_dir / "shows" / "space-patrol.toml").write_text("not a show")  # broken
    found = suggest.suggest(server(shows), imdb.Database(), shows)
    assert found.shows[0].slug == "space-patrol-2"  # its name is taken
    path = suggest.write(found.shows[0])
    with pytest.raises(FileExistsError):
        suggest.write(found.shows[0])
    assert load_show(path).title == "Space Patrol"


def test_slugify() -> None:
    assert suggest.slugify("Doctor Who (2005)", set()) == "doctor-who-2005"
    assert suggest.slugify("Pokémon", set()) == "pokemon"
    assert suggest.slugify("日本", set()) == "show"
    assert suggest.slugify("Q", {"q", "q-2"}) == "q-3"


def test_cli_suggest(monkeypatch: pytest.MonkeyPatch, imdb_db: Path, shows, few, config_dir):
    from plexlists import cli

    monkeypatch.setattr(cli, "connect_plex", lambda url, token: server(shows))
    out = invoke("suggest", "--dry-run")
    assert "space-patrol" in out and "imdb-picks" in out
    assert "Skipping Home Videos: not found on IMDb" in out
    assert not (config_dir / "shows").exists()
    out = invoke("suggest", "--yes")
    assert "Wrote" in out
    assert {p.name for p in (config_dir / "shows").iterdir()} == {
        "space-patrol.toml",
        "imdb-picks.toml",
    }
    assert "Space Patrol" in invoke("shows")
    out = invoke("suggest", "--yes")  # nothing new now
    assert "Nothing to suggest" in out


def test_cli_suggest_needs_imdb_data() -> None:
    out = invoke("suggest", "--dry-run")
    assert "imdb update" in out
