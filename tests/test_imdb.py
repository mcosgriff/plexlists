"""The local IMDb database: download, build, queries."""

import os
from pathlib import Path

import pytest

from plexlists import imdb
from tests.imdbdata import write_files
from tests.test_cli import invoke


def test_build_keeps_rated_titles(imdb_db: Path) -> None:
    db = imdb.Database()
    series = db.find_series("Star Trek: The Next Generation")
    assert series is not None and series.id == "tt0092455"
    eps = db.episodes(series.id)
    assert [(e.season, e.episode) for e in eps][:3] == [(1, 4), (1, 9), (2, 9)]  # aired order
    assert "Unrated" not in {e.title for e in eps}
    shining = db.title("tt0081505")
    assert shining is not None
    assert (shining.year, shining.minutes, shining.genres) == (1980, 146, ("Drama", "Horror"))
    assert db.built()


def test_films_query(imdb_db: Path) -> None:
    db = imdb.Database()
    films = list(db.films(("movie",), 1000, 7.5))
    assert [f.title for f in films] == [
        "The Shining",
        "The Thing",
        "Predator",
        "Halloween",
    ]  # most votes first


def test_missing_database() -> None:
    assert imdb.open_db() is None
    with pytest.raises(imdb.ImdbError, match="imdb update"):
        imdb.Database()


@pytest.fixture
def mirror(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Serve the test files from a file:// URL in place of datasets.imdbws.com."""
    folder = tmp_path / "mirror"
    write_files(folder)
    monkeypatch.setattr(imdb, "BASE_URL", folder.as_uri() + "/")
    return folder


def test_update_downloads_builds_and_cleans_up(mirror: Path, config_dir: Path) -> None:
    seen: list[str] = []
    assert imdb.update(progress=lambda what, done, total: seen.append(what))
    assert imdb.db_file().is_file()
    assert any("title.basics" in s for s in seen)
    assert not (config_dir / "imdb-download").exists()
    assert imdb.Database().title("tt0084787") is not None


def test_update_skips_recent_data(mirror: Path) -> None:
    assert imdb.update()
    assert not imdb.update()
    assert imdb.update(force=True)
    old = imdb.db_file().stat().st_mtime - 8 * 86400
    os.utime(imdb.db_file(), (old, old))
    assert imdb.update()


def test_update_failure_keeps_the_old_database(mirror: Path) -> None:
    imdb.update()
    (mirror / "title.episode.tsv.gz").unlink()
    with pytest.raises(OSError):
        imdb.update(force=True)
    assert imdb.Database().title("tt0084787") is not None


def test_cli(mirror: Path) -> None:
    assert "No IMDb data yet" in invoke("imdb", "status")
    assert "IMDb data updated" in invoke("imdb", "update")
    assert "not updating" in invoke("imdb", "update")
    assert "days old" in invoke("imdb", "status")
