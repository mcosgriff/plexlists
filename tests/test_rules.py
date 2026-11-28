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
