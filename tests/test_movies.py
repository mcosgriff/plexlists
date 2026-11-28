"""Movies files: films only, matched by IMDb ID, built as collections in a movie library."""

import copy
from typing import Any

import pytest

from plexlists.models import ShowFileError, parse_show
from tests.fakeplex import FakeServer, FakeShow, Guid, Item, Section
from tests.test_cli import invoke, use

MOVIES: dict[str, Any] = {
    "show": {"title": "Holiday Movies", "movies": True, "prefix": ""},
    "playlists": [
        {
            "key": "xmas",
            "name": "Christmas Movies",
            "poster_from": "Die Hard",
            "films": [
                {"name": "Elf", "year": 2003, "imdb": "tt0319343", "minutes": 97},
                {"name": "Die Hard", "year": 1988, "imdb": "tt0095016", "note": "Yes"},
                {"name": "Scrooged", "year": 1988},
            ],
        }
    ],
}


def movie(rk: int, title: str, year: int, imdb: str | None = None) -> Item:
    return Item(rk, title, year=year, guids=[Guid(f"imdb://{imdb}")] if imdb else [])


def server_with(*movies: Item) -> FakeServer:
    return FakeServer(FakeShow("Not a TV show", []), list(movies))


def test_movies_file_parses_inline_films() -> None:
    s = parse_show(MOVIES, "hol")
    p = s.playlists["xmas"]
    assert s.movies
    assert s.plex_name("xmas") == "Christmas Movies"
    assert [e.film for e in p.episodes] == ["tt0319343", "tt0095016", "scrooged_1988"]
    assert s.films["tt0319343"].imdb == "tt0319343"
    assert s.films["scrooged_1988"].imdb == ""
    assert p.episodes[1].note == "Yes"
    assert p.poster_from == "tt0095016"  # a film's name becomes its key
    assert s.runtime("xmas") == 97 + 120 + 120


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda d: d["playlists"][0]["films"][0].update(imdb="319343"), "imdb must look like"),
        (lambda d: d["playlists"][0]["films"].append([1, "Pilot"]), "only films"),
        (lambda d: d["playlists"][0].update(episodes=d["playlists"][0].pop("films")), "'films'"),
        (lambda d: d["playlists"][0]["films"][0].pop("year"), "missing 'year'"),
        (
            lambda d: d["playlists"][0]["films"].append(
                {"name": "Elf 2", "year": 2003, "imdb": "tt0319343"}
            ),
            "differs from another entry",
        ),
    ],
)
def test_movies_file_validation(mutate, message: str) -> None:
    data = copy.deepcopy(MOVIES)
    mutate(data)
    with pytest.raises(ShowFileError, match=message):
        parse_show(data, "hol")


def test_same_film_in_two_playlists_is_shared() -> None:
    data = copy.deepcopy(MOVIES)
    die_hard = {"name": "Die Hard", "year": 1988, "imdb": "tt0095016"}
    data["playlists"].append({"key": "ny", "name": "New Year's", "films": [die_hard]})
    s = parse_show(data, "hol")
    assert s.playlists["ny"].episodes[0].film == "tt0095016"
    assert len(s.films) == 3


def test_builtin_holidays(shows) -> None:
    h = shows["holidays"]
    assert h.movies
    assert set(h.playlists) >= {"christmas", "thanksgiving", "halloween"}
    for p in h.playlists.values():
        films = [h.films[e.film] for e in p.episodes]
        assert all(f.imdb for f in films), p.key
        assert len({f.imdb for f in films}) == len(films), f"{p.key}: duplicate film"
        assert [f.year for f in films] == sorted(f.year for f in films), f"{p.key}: by year"
    names = {k: {h.films[e.film].name for e in p.episodes} for k, p in h.playlists.items()}
    assert "Die Hard" in names["christmas"]
    assert "Planes, Trains & Automobiles" in names["thanksgiving"]


def test_build_collection_matches_by_imdb_id(monkeypatch, config_dir) -> None:
    (config_dir / "shows").mkdir(parents=True)
    (config_dir / "shows" / "hol.toml").write_text(
        '[show]\ntitle = "Holiday Movies"\nmovies = true\nprefix = ""\n'
        '[[playlists]]\nkey = "xmas"\nname = "Christmas Movies"\nfilms = [\n'
        '  { name = "Elf", year = 2003, imdb = "tt0319343" },\n'
        '  { name = "Die Hard", year = 1988, imdb = "tt0095016" },\n'
        '  { name = "Scrooged", year = 1988 },\n'
        '  { name = "Krampus", year = 2015, imdb = "tt3850590" },\n]\n'
    )
    server = server_with(
        movie(1, "Scrooged", 1988),  # no IMDb ID in Plex: found by title and year
        movie(2, "Die Hard (Director's Cut)", 1989, "tt0095016"),  # title and year differ
        movie(3, "Elf", 2003, "tt0319343"),
        movie(4, "Elf", 2018, "tt9999999"),
    )
    use(monkeypatch, server)
    out = invoke("hol", "build", "xmas", "--collection", "--no-artwork")
    assert "created" in out
    assert "skip Krampus" in out
    (col,) = server.library.secs[1].colls
    assert col.title == "Christmas Movies"
    assert col.keys() == [3, 2, 1]  # the file's order, not release order
    assert "unchanged" in invoke("hol", "build", "xmas", "--collection", "--no-artwork")


def test_collection_goes_in_the_library_with_most_films(monkeypatch, shows) -> None:
    h = shows["holidays"]
    films = [h.films[e.film] for e in h.playlists["valentines"].episodes]
    server = server_with(movie(1, films[0].name, films[0].year, films[0].imdb))
    kids = Section(
        "movie", [movie(10 + n, f.name, f.year, f.imdb) for n, f in enumerate(films[1:4])]
    )
    server.library.secs.append(kids)
    use(monkeypatch, server)
    invoke("holidays", "build", "valentines", "--collection", "--no-artwork")
    assert server.library.secs[1].colls == []
    (col,) = kids.colls
    assert col.keys() == [10, 11, 12]
    # As a playlist, every film is included, whichever library it's in.
    invoke("holidays", "build", "valentines", "--no-artwork")
    assert server.pls[0].keys() == [1, 10, 11, 12]


def test_server_without_any_of_the_films(monkeypatch) -> None:
    server = server_with(movie(1, "Heat", 1995, "tt0113277"))
    use(monkeypatch, server)
    out = invoke("holidays", "build", "christmas", "--collection")
    assert "None of Holiday Movies's films are in a movie library." in out
    assert "--show-title" not in out
    assert "Holiday Movies: not in your Plex library" in invoke("build-all")


def test_each_movie_library_is_scanned_once_per_session() -> None:
    from plexlists.service import Session

    server = server_with(
        movie(1, "Elf", 2003, "tt0319343"), movie(2, "Die Hard", 1988, "tt0095016")
    )
    (movies,) = [s for s in server.library.secs if s.type == "movie"]
    session = Session(server)
    for slug in ("one", "two", "three"):
        lib = session.library(parse_show(copy.deepcopy(MOVIES), slug))
        assert {m.ratingKey for m in lib.films.values()} == {1, 2}
    assert movies.all_calls == 1

    session.forget()  # e.g. the TUI's reload: films may have been added
    session.library(parse_show(copy.deepcopy(MOVIES), "one"))
    assert movies.all_calls == 2
