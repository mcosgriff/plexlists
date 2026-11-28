"""Small stand-ins for IMDb's dataset files, in their real format."""

from __future__ import annotations

import gzip
from pathlib import Path

N = r"\N"

# (id, type, title, year, minutes, genres, rating, votes)
TITLES = [
    (
        "tt0092455",
        "tvSeries",
        "Star Trek: The Next Generation",
        1987,
        44,
        "Action,Adventure,Sci-Fi",
        8.7,
        153000,
    ),
    ("tt0708807", "tvEpisode", "The Inner Light", 1992, 46, "Action,Adventure,Drama", 9.5, 9829),
    (
        "tt0708802",
        "tvEpisode",
        "The Best of Both Worlds",
        1990,
        45,
        "Action,Adventure,Sci-Fi",
        9.3,
        6721,
    ),
    (
        "tt0708803",
        "tvEpisode",
        "The Best of Both Worlds Part II",
        1990,
        45,
        "Action,Adventure,Sci-Fi",
        9.2,
        6301,
    ),
    ("tt0708704", "tvEpisode", "The Measure of a Man", 1989, 45, "Drama,Sci-Fi", 9.2, 7328),
    ("tt0708895", "tvEpisode", "Yesterday's Enterprise", 1990, 45, "Action,Sci-Fi", 9.2, 7152),
    ("tt0708758", "tvEpisode", "Q Who", 1989, 46, "Action,Sci-Fi", 8.9, 5942),
    ("tt0708700", "tvEpisode", "I Borg", 1992, 45, "Sci-Fi", 8.8, 5083),
    ("tt0708701", "tvEpisode", "Code of Honor", 1987, 46, "Sci-Fi", 4.9, 3900),
    ("tt0708702", "tvEpisode", "Obscure One", 1988, 46, "Sci-Fi", 9.9, 40),
    ("tt0081505", "movie", "The Shining", 1980, 146, "Drama,Horror", 8.4, 1100000),
    ("tt0087800", "movie", "A Nightmare on Elm Street", 1984, 91, "Horror", 7.4, 260000),
    ("tt0084787", "movie", "The Thing", 1982, 109, "Horror,Mystery,Sci-Fi", 8.2, 480000),
    ("tt0093773", "movie", "Predator", 1987, 107, "Action,Adventure,Horror", 7.8, 450000),
    ("tt0080761", "movie", "Friday the 13th", 1980, 95, "Horror,Mystery", 6.4, 150000),
    ("tt0083907", "movie", "The Evil Dead", 1981, 85, "Horror", 7.4, 220000),
    ("tt0099999", "movie", "Tiny Horror", 1985, 80, "Horror", 9.1, 300),
    ("tt0077651", "movie", "Halloween", 1978, 91, "Horror,Thriller", 7.7, 310000),
    ("tt0089218", "tvMovie", "A TV Horror", 1985, 90, "Horror", 8.0, 5000),
    # A series no built-in show covers, for suggestions: 12 episodes over 3 seasons.
    ("tt0100001", "tvSeries", "Space Patrol", 1990, 30, "Sci-Fi", 7.5, 8000),
    *(
        (f"tt01001{n:02d}", "tvEpisode", f"Patrol {n}", 1990, 30, "Sci-Fi", 6 + n / 10, 500)
        for n in range(1, 13)
    ),
]
# (id, parent, season, episode)
EPISODES = [
    ("tt0708807", "tt0092455", 5, 25),
    ("tt0708802", "tt0092455", 3, 26),
    ("tt0708803", "tt0092455", 4, 1),
    ("tt0708704", "tt0092455", 2, 9),
    ("tt0708895", "tt0092455", 3, 15),
    ("tt0708758", "tt0092455", 2, 16),
    ("tt0708700", "tt0092455", 5, 23),
    ("tt0708701", "tt0092455", 1, 4),
    ("tt0708702", "tt0092455", 1, 9),
    ("tt0900000", "tt0092455", 1, 10),  # no rating: left out
    *((f"tt01001{n:02d}", "tt0100001", (n - 1) // 4 + 1, (n - 1) % 4 + 1) for n in range(1, 13)),
]


def _write(path: Path, header: str, rows: list[tuple]) -> Path:
    with gzip.open(path, "wt", encoding="utf-8") as f:
        f.write(header + "\n")
        for r in rows:
            f.write("\t".join(N if v is None else str(v) for v in r) + "\n")
    return path


def write_files(folder: Path) -> dict[str, Path]:
    """The three files `imdb.update` downloads, named as IMDb names them."""
    folder.mkdir(parents=True, exist_ok=True)
    ratings = _write(
        folder / "title.ratings.tsv.gz",
        "tconst\taverageRating\tnumVotes",
        [(t[0], t[6], t[7]) for t in TITLES],
    )
    basics = _write(
        folder / "title.basics.tsv.gz",
        "tconst\ttitleType\tprimaryTitle\toriginalTitle\tisAdult\tstartYear\tendYear"
        "\truntimeMinutes\tgenres",
        [(t[0], t[1], t[2], t[2], 0, t[3], None, t[4], t[5]) for t in TITLES]
        + [("tt0900000", "tvEpisode", "Unrated", "Unrated", 0, 1988, None, 45, "Sci-Fi")],
    )
    episodes = _write(
        folder / "title.episode.tsv.gz",
        "tconst\tparentTconst\tseasonNumber\tepisodeNumber",
        EPISODES,
    )
    return {"title.ratings": ratings, "title.basics": basics, "title.episode": episodes}
