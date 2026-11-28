"""Playlists built from IMDb's ratings: a show's top-rated episodes."""

import copy
from pathlib import Path
from typing import Any

import pytest

from plexlists import imdb
from plexlists.models import Rule, ShowFileError, discover, parse_show
from tests.test_cli import invoke

TOP: dict[str, Any] = {
    "show": {"title": "Star Trek: The Next Generation", "imdb": "tt0092455", "prefix": "TNG: "},
    "playlists": [{"key": "top", "name": "Top on IMDb", "rule": {"top": 5}}],
}


def test_rule_parses_with_a_description() -> None:
    p = parse_show(TOP, "tng").playlists["top"]
    assert p.rule == Rule(top=5)
    assert p.episodes == ()
    assert p.description == "The 5 highest-rated episodes on IMDb, in the order they aired"
    rule = Rule(min_rating=8.5, seasons=(3, 5), order="rating")
    assert rule.describe() == (
        "Episodes chosen by their IMDb rating, rated 8.5 or higher, seasons 3–5, best first"
    )


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda d: d["playlists"][0]["rule"].update(top=-1), "can't be negative"),
        (lambda d: d["playlists"][0]["rule"].update(min_rating=11), "from 0 to 10"),
        (lambda d: d["playlists"][0]["rule"].update(seasons=[5, 3]), "[first, last]"),
        (lambda d: d["playlists"][0]["rule"].update(order="random"), "'order' must be"),
        (lambda d: d["playlists"][0]["rule"].update(genres=["Drama"]), "unknown genres"),
        (lambda d: d["playlists"][0].update(rule=5), "must be a table"),
        (lambda d: d["playlists"][0].update(episodes=[[1, "Pilot"]]), "pick one"),
        (lambda d: d["show"].update(imdb="92455"), "imdb must look like"),
    ],
)
def test_rule_validation(mutate, message: str) -> None:
    data = copy.deepcopy(TOP)
    mutate(data)
    with pytest.raises(ShowFileError, match=message.replace("[", r"\[")):
        parse_show(data, "tng")


def _episodes(imdb_db: Path) -> list[imdb.Title]:
    return imdb.Database().episodes("tt0092455")


def test_pick_top_episodes_in_aired_order(imdb_db: Path) -> None:
    picked = imdb.pick_episodes(_episodes(imdb_db), Rule(top=4))
    assert [e.title for e in picked] == [
        "Obscure One",  # 9.9 from 40 votes: min_votes is what keeps these out
        "The Measure of a Man",
        "The Best of Both Worlds",
        "The Inner Light",
    ]


def test_pick_filters(imdb_db: Path) -> None:
    eps = _episodes(imdb_db)
    best = imdb.pick_episodes(eps, Rule(top=3, min_votes=1000, order="rating"))
    assert [e.title for e in best] == [
        "The Inner Light",
        "The Best of Both Worlds",
        "The Measure of a Man",  # 9.2 with more votes than Yesterday's Enterprise
    ]
    season_3 = imdb.pick_episodes(eps, Rule(seasons=(3, 3)))
    assert [e.title for e in season_3] == ["Yesterday's Enterprise", "The Best of Both Worlds"]
    assert [e.title for e in imdb.pick_episodes(eps, Rule(min_rating=9.3, min_votes=1000))] == [
        "The Best of Both Worlds",
        "The Inner Light",
    ]


def test_builtin_top_playlist_is_filled_in(imdb_db: Path) -> None:
    shows, errors = discover(None)
    assert not errors
    p = shows["tng"].playlists["top"]
    assert len(p.episodes) == 9  # every rated episode in the test data: fewer than 20
    assert p.episodes[0].note.startswith("IMDb ")
    assert not p.unresolved


def test_without_data_rule_playlists_say_why(config_dir: Path) -> None:
    shows, _ = discover(None)
    p = shows["tng"].playlists["top"]
    assert p.episodes == () and "imdb update" in p.unresolved


def test_series_found_by_title_without_an_id(imdb_db: Path) -> None:
    data = copy.deepcopy(TOP)
    del data["show"]["imdb"]
    show = imdb.apply_rules(parse_show(data, "tng"), imdb.Database())
    assert len(show.playlists["top"].episodes) == 5
    data["show"]["title"] = "Not on IMDb"
    show = imdb.apply_rules(parse_show(data, "tng"), imdb.Database())
    assert "isn't a series on IMDb" in show.playlists["top"].unresolved


def test_build_top_playlist(plex, imdb_db: Path) -> None:
    out = invoke("tng", "build", "top", "--no-artwork")
    assert "TNG: Top 20 on IMDb" in out and "created" in out
    # The fake library holds the episodes the built-in lists name; these aren't among them.
    assert "MISS S1 Code of Honor" in out and "MISS S1 Obscure One" in out
    (pl,) = plex.pls
    titles = [item.title for _, item in pl.entries]
    assert titles[:3] == ["The Measure of a Man", "Q Who", "Yesterday's Enterprise"]
    assert "The Best of Both Worlds (1)" in titles and "The Best of Both Worlds (2)" in titles
    assert "I, Borg" in titles  # IMDb calls it "I Borg"
    assert "unchanged" in invoke("tng", "build", "top", "--no-artwork")


def test_build_without_data_says_what_to_do(plex) -> None:
    out = invoke("tng", "build", "top", "--no-artwork")
    assert "skipped — no IMDb data yet: run `plexlists imdb update`" in out
    out = invoke("build-all", "--no-artwork")
    assert "Top 20 on IMDb" not in out
    assert "built from IMDb ratings: run plexlists imdb update" in out
    assert "IMDb" not in invoke("build-all", "--no-artwork", "--quiet")


# ------------------------------------------------------------------------ films

HORROR: dict[str, Any] = {
    "show": {"title": "IMDb Picks", "movies": True, "prefix": ""},
    "playlists": [
        {
            "key": "80s-horror",
            "name": "80s Horror",
            "rule": {"genres": ["Horror"], "years": [1980, 1989]},
        }
    ],
}


def write_movies_file(config_dir: Path, rule: dict[str, Any]) -> None:
    lines = [
        "[show]",
        'title = "IMDb Picks"',
        "movies = true",
        'prefix = ""',
        "",
        "[[playlists]]",
        'key = "80s-horror"',
        'name = "80s Horror"',
        "rule = { " + ", ".join(f"{k} = {v!r}".replace("'", '"') for k, v in rule.items()) + " }",
    ]
    folder = config_dir / "shows"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "picks.toml").write_text("\n".join(lines) + "\n")


def test_film_rule_parses() -> None:
    p = parse_show(HORROR, "picks").playlists["80s-horror"]
    assert p.rule is not None and p.rule.films
    assert p.rule.min_votes == 1000  # films default to a vote floor
    assert p.rule.order == "year"
    assert p.description == "Horror films on IMDb, 1980–1989, by year"
    top = Rule(
        films=True, top=10, genres=("Horror", "Comedy"), exclude_genres=("Music",), order="year"
    )
    assert top.describe() == (
        "Your 10 highest-rated Horror and Comedy films on IMDb, not Music, by year"
    )


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda r: r.update(seasons=[1, 2]), "unknown seasons"),
        (lambda r: r.update(order="aired"), "'order' must be one of year, rating"),
        (lambda r: r.update(types=["tvSeries"]), "unknown type 'tvSeries'"),
        (lambda r: r.update(genres="Horror"), "'genres' must be a list"),
        (lambda r: r.update(years=[1989]), "[first, last]"),
    ],
)
def test_film_rule_validation(mutate, message: str) -> None:
    data = copy.deepcopy(HORROR)
    mutate(data["playlists"][0]["rule"])
    with pytest.raises(ShowFileError, match=message.replace("[", r"\[")):
        parse_show(data, "picks")


def test_pick_films(imdb_db: Path) -> None:
    db = imdb.Database()
    rule = parse_show(HORROR, "picks").playlists["80s-horror"].rule
    assert rule is not None
    assert [f.title for f in imdb.pick_films(db, rule)] == [
        "The Shining",  # 8.4
        "The Thing",
        "Predator",
        "A Nightmare on Elm Street",  # 7.4, more votes than The Evil Dead
        "The Evil Dead",
        "Friday the 13th",
        # not Tiny Horror (300 votes), Halloween (1978) or A TV Horror (a tvMovie)
    ]
    from dataclasses import replace

    picky = replace(rule, exclude_genres=("Sci-Fi", "Action"), min_rating=7.4)
    assert [f.title for f in imdb.pick_films(db, picky)] == [
        "The Shining",
        "A Nightmare on Elm Street",
        "The Evil Dead",
    ]
    tv = replace(rule, types=("movie", "tvMovie"), min_votes=0)
    assert "A TV Horror" in {f.title for f in imdb.pick_films(db, tv)}


def _library(monkeypatch: pytest.MonkeyPatch) -> Any:
    from tests.fakeplex import FakeServer, FakeShow, Guid, Item
    from tests.test_cli import use

    def movie(rk: int, title: str, year: int, imdb_id: str | None) -> Item:
        return Item(rk, title, year=year, guids=[Guid(f"imdb://{imdb_id}")] if imdb_id else [])

    server = FakeServer(
        FakeShow("Not a TV show", []),
        [
            movie(1, "The Evil Dead", 1981, "tt0083907"),
            movie(2, "Predator", 1987, "tt0093773"),
            movie(3, "The Shining", 1980, "tt0081505"),
            movie(4, "Friday the 13th", 1980, "tt0080761"),
            movie(5, "The Thing", 1982, None),  # no IMDb ID in Plex: not searched for
            movie(6, "Elf", 2003, "tt0319343"),
        ],
    )
    use(monkeypatch, server)
    return server


def test_build_film_rule_keeps_what_you_have(monkeypatch, imdb_db: Path, config_dir) -> None:
    server = _library(monkeypatch)
    write_movies_file(config_dir, {"genres": ["Horror"], "years": [1980, 1989]})
    out = invoke("picks", "build", "80s-horror", "--no-artwork")
    assert "80s Horror: 4 items, all matched — created" in out
    assert "skip" not in out  # films you don't have aren't listed
    (pl,) = server.pls
    assert [i.title for _, i in pl.entries] == [
        "Friday the 13th",  # by year, then title
        "The Shining",
        "The Evil Dead",
        "Predator",
    ]


def test_film_rule_top_is_the_best_you_have(monkeypatch, imdb_db: Path, config_dir) -> None:
    server = _library(monkeypatch)
    write_movies_file(
        config_dir, {"genres": ["Horror"], "years": [1980, 1989], "top": 2, "order": "rating"}
    )
    invoke("picks", "build", "80s-horror", "--no-artwork")
    (pl,) = server.pls
    assert [i.title for _, i in pl.entries] == ["The Shining", "Predator"]

    write_movies_file(config_dir, {"genres": ["Horror"], "years": [1980, 1989], "top": 2})
    out = invoke("picks", "build", "80s-horror", "--collection", "--no-artwork")
    assert "created" in out
    (col,) = server.library.secs[1].colls
    assert [i.title for i in col.items()] == ["The Shining", "Predator"]  # by year


def test_show_with_plex_lists_the_films_you_have(monkeypatch, imdb_db: Path, config_dir) -> None:
    _library(monkeypatch)
    write_movies_file(config_dir, {"genres": ["Horror"], "years": [1980, 1989]})
    offline = invoke("picks", "show", "80s-horror")
    assert "A Nightmare on Elm Street" in offline  # every candidate, without Plex
    out = invoke("picks", "show", "80s-horror", "--plex")
    assert "A Nightmare on Elm Street" not in out  # not in the library
    for title in ("Friday the 13th", "The Shining", "The Evil Dead", "Predator"):
        assert title in out
    assert "4 items" in out


def test_per_season_rule(imdb_db: Path) -> None:
    rule = Rule(per_season=1)
    assert (
        rule.describe() == "The best-rated episode of each season on IMDb, in the order they aired"
    )
    assert (
        Rule(per_season=2, top=5)
        .describe()
        .startswith("The 2 best-rated episodes of each season on IMDb, 5 at most")
    )
    picked = imdb.pick_episodes(_episodes(imdb_db), Rule(per_season=1, min_votes=1000))
    assert [(e.season, e.title) for e in picked] == [
        (1, "Code of Honor"),
        (2, "The Measure of a Man"),
        (3, "The Best of Both Worlds"),
        (4, "The Best of Both Worlds Part II"),
        (5, "The Inner Light"),
    ]
    data = copy.deepcopy(TOP)
    data["playlists"][0]["rule"] = {"per_season": 1}
    assert parse_show(data, "tng").playlists["top"].rule == Rule(per_season=1)
