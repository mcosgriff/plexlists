import pytest

from plexlists.matching import Library
from plexlists.models import Ep
from tests.conftest import film_items, library_for
from tests.fakeplex import Item


@pytest.mark.parametrize("style", ["tmdb", "tvdb"])
@pytest.mark.parametrize(
    "slug",
    [
        "atlantis",
        "babylon5",
        "defiance",
        "ds9",
        "enterprise",
        "sg1",
        "tng",
        "tos",
        "voyager",
        "xfiles",
    ],
)
def test_every_entry_matches(shows, slug: str, style: str) -> None:
    show = shows[slug]
    films = dict(zip(show.films, film_items(show), strict=True))
    lib = Library(library_for(show, style), films)
    for p in show.playlists.values():
        for e in p.episodes:
            assert lib.match(e), f"{slug}/{p.key}: {e.title} ({style})"


def test_combined_file_vs_split_parts() -> None:
    combined = Library([Item(1, "Encounter at Farpoint", 1, 1)])
    split = Library(
        [Item(1, "Encounter at Farpoint (1)", 1, 1), Item(2, "Encounter at Farpoint (2)", 1, 2)]
    )
    ep = Ep(1, "Encounter at Farpoint")
    assert [i.ratingKey for i in combined.match(ep)] == [1]
    assert [i.ratingKey for i in split.match(ep)] == [1, 2]
    # Asking for a specific part of a combined file gives the combined file.
    assert [i.ratingKey for i in combined.match(Ep(1, "Encounter at Farpoint (2)"))] == [1]


def test_part_spanning_seasons() -> None:
    lib = Library(
        [
            Item(1, "The Best of Both Worlds, Part I", 3, 26),
            Item(2, "The Best of Both Worlds, Part II", 4, 1),
        ]
    )
    assert [i.ratingKey for i in lib.match(Ep(4, "The Best of Both Worlds (2)"))] == [2]


def test_ambiguous_title_does_not_guess() -> None:
    lib = Library([Item(1, "Home", 4, 2), Item(2, "Home", 4, 3)])
    assert lib.match(Ep(4, "Home")) == []


def test_season_breaks_ties() -> None:
    lib = Library([Item(1, "Home", 2, 2), Item(2, "Home", 4, 3)])
    assert [i.ratingKey for i in lib.match(Ep(4, "Home"))] == [2]


def test_fuzzy_substring_fallback() -> None:
    lib = Library([Item(1, "The Sixth Extinction II: Amor Fati", 7, 2)])
    assert lib.match(Ep(7, "Amor Fati"))


def test_fuzzy_fallback_matches_whole_words() -> None:
    lib = Library([Item(1, "Patrol 1", 1, 1), Item(2, "Homecoming", 1, 2)])
    assert lib.match(Ep(3, "Patrol 12")) == []
    assert lib.match(Ep(1, "Coming")) == []
    assert [e.ratingKey for e in lib.match(Ep(1, "Patrol 1: The Return"))] == [1]


def test_suggestions_for_typos() -> None:
    lib = Library([Item(1, "Peak Performance", 2, 21)])
    assert lib.match(Ep(2, "Peek Performence")) == []
    assert lib.suggest(Ep(2, "Peek Performence")) == ["Peak Performance"]


# ------------------------------------------------------------------- IMDb IDs


def _ep(rk: int, title: str, season: int, index: int, imdb: str | None = None):
    from tests.fakeplex import Guid, Item

    return Item(rk, title, season, index, guids=[Guid(f"imdb://{imdb}")] if imdb else [])


def test_imdb_id_wins_over_a_different_title() -> None:
    lib = Library([_ep(1, "Sins of the Father", 3, 17, "tt0708780"), _ep(2, "Sarek", 3, 23)])
    assert [e.ratingKey for e in lib.match(Ep(3, "Sins of The Fathers", imdb="tt0708780"))] == [1]


def test_imdb_id_settles_a_fuzzy_title() -> None:
    lib = Library(
        [_ep(1, "The Sixth Extinction II: Amor Fati", 7, 4), _ep(2, "Amor", 7, 9, "tt0751185")]
    )
    assert [e.ratingKey for e in lib.match(Ep(7, "Amor Fati"))] == [1]  # fuzzy, by title
    assert [e.ratingKey for e in lib.match(Ep(7, "Amor Fati", imdb="tt0751185"))] == [2]


def test_title_wins_when_it_finds_every_part() -> None:
    """A two-parter Plex stores as two files may give both, or only one, IMDb's single ID."""
    parts = [
        _ep(1, "Encounter at Farpoint (1)", 1, 1, "tt0094030"),
        _ep(2, "Encounter at Farpoint (2)", 1, 2),
    ]
    lib = Library(parts)
    got = lib.match(Ep(1, "Encounter at Farpoint", imdb="tt0094030"))
    assert [e.ratingKey for e in got] == [1, 2]


def test_unknown_imdb_id_falls_back_to_title() -> None:
    lib = Library([_ep(1, "Q Who", 2, 16)])  # Plex has no IMDb ID for it
    assert [e.ratingKey for e in lib.match(Ep(2, "Q Who", imdb="tt0708758"))] == [1]
    assert lib.match(Ep(2, "Not There", imdb="tt0708758")) == []
