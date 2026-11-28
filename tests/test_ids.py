"""Playlists and collections are remembered by Plex ID: renamed in place, never orphaned."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from plexlists import cli
from tests.fakeplex import FakePlaylist, buildable
from tests.test_cli import invoke

BUILTIN = Path(cli.__file__).parent / "shows" / "tng.toml"


def edit_tng(config_dir: Path, old: str, new: str) -> None:
    """Write a user copy of tng.toml (which replaces the built-in one) with one change."""
    path = config_dir / "shows" / "tng.toml"
    text = path.read_text() if path.exists() else BUILTIN.read_text()
    assert old in text
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.replace(old, new, 1))


def test_renamed_playlist_is_renamed_in_place(plex, config_dir) -> None:
    invoke("tng", "build", "borg", "--no-artwork")
    (pl,) = plex.pls
    pl.posters.append("custom.jpg")

    edit_tng(config_dir, 'name = "The Borg"', 'name = "Resistance Is Futile"')
    out = invoke("tng", "build", "borg", "--dry-run", "--no-artwork")
    assert "would rename from 'TNG: The Borg'" in out
    assert pl.title == "TNG: The Borg"

    out = invoke("tng", "build", "borg", "--no-artwork")
    assert "renamed from 'TNG: The Borg'" in out
    assert plex.pls == [pl]  # same playlist, so its poster stays
    assert pl.title == "TNG: Resistance Is Futile"
    assert "unchanged" in invoke("tng", "build", "borg", "--no-artwork")


def test_prefix_change_renames_every_playlist(plex, config_dir, shows) -> None:
    invoke("tng", "build", "--all", "--no-artwork")
    before = {p.ratingKey for p in plex.pls}
    edit_tng(config_dir, 'prefix = "TNG: "', 'prefix = "Star Trek TNG - "')
    out = invoke("tng", "build", "--all", "--no-artwork")
    assert out.count("renamed from") == len(buildable(shows["tng"]))
    assert {p.ratingKey for p in plex.pls} == before
    assert all(p.title.startswith("Star Trek TNG - ") for p in plex.pls)


def test_remove_finds_a_renamed_playlist(plex, config_dir) -> None:
    invoke("tng", "build", "borg", "--no-artwork")
    edit_tng(config_dir, 'name = "The Borg"', 'name = "Borg Saga"')
    assert "Deleted 1 playlist" in invoke("tng", "remove", "borg", "--yes")
    assert plex.pls == []


def test_untracked_playlist_is_adopted_by_name(plex, config_dir) -> None:
    """Playlists built before plexlists remembered IDs are found by name, then remembered."""
    mine = FakePlaylist(plex, 1, "TNG: The Borg", [])
    plex.pls.append(mine)
    invoke("tng", "build", "borg", "--no-artwork")
    assert plex.pls == [mine] and mine.leafCount > 0
    edit_tng(config_dir, 'name = "The Borg"', 'name = "Borg Saga"')
    invoke("tng", "build", "borg", "--no-artwork")
    assert plex.pls == [mine] and mine.title == "TNG: Borg Saga"


def test_renamed_collection_is_renamed_in_place(plex, config_dir) -> None:
    invoke("tng", "build", "borg", "--collection", "--no-artwork")
    (col,) = plex.show.library_section.colls
    edit_tng(config_dir, 'name = "The Borg"', 'name = "Borg Saga"')
    out = invoke("tng", "build", "borg", "--collection", "--no-artwork")
    assert "renamed from 'TNG: The Borg'" in out
    assert plex.show.library_section.colls == [col]
    assert col.title == "TNG: Borg Saga"


def test_each_user_keeps_their_own_ids(
    monkeypatch: pytest.MonkeyPatch, plex, make_server, shows, config_dir
) -> None:
    theirs = {name: make_server(shows["tng"]) for name in ("alice", "bob")}
    for server in theirs.values():
        server.machineIdentifier = plex.machineIdentifier  # same server, different users
    theirs["bob"].next_rk = 2000  # Plex IDs are unique across a server's users
    monkeypatch.setattr(cli, "connect_user", lambda server, user: theirs[user])
    invoke("tng", "build", "borg", "--no-artwork", "-u", "alice", "-u", "bob")
    edit_tng(config_dir, 'name = "The Borg"', 'name = "Borg Saga"')
    out = invoke("tng", "build", "borg", "--no-artwork", "-u", "alice", "-u", "bob")
    assert out.count("renamed from") == 2
    assert [p.title for s in theirs.values() for p in s.pls] == ["TNG: Borg Saga"] * 2


def drop_borg(config_dir: Path) -> None:
    """Take the 'borg' playlist out of a user copy of tng.toml."""
    edit_tng(config_dir, 'key = "borg"', 'key = "borg_gone"')
    path = config_dir / "shows" / "tng.toml"
    text = path.read_text()
    start = text.rindex("[[playlists]]", 0, text.index('key = "borg_gone"'))
    end = text.find("[[playlists]]", start + 1)
    path.write_text(text[:start] + (text[end:] if end != -1 else ""))


def test_prune_deletes_only_what_left_the_show_file(plex, config_dir, shows) -> None:
    invoke("tng", "build", "--all", "--no-artwork")
    mine = FakePlaylist(plex, 1, "TNG: My Own List", [])
    plex.pls.append(mine)
    assert "No playlists to prune" in invoke("tng", "prune", "--yes")

    drop_borg(config_dir)
    out = invoke("tng", "prune", "--yes")
    assert "TNG: The Borg" in out and "Deleted 1 playlist" in out
    titles = {p.title for p in plex.pls}
    assert "TNG: The Borg" not in titles
    assert "TNG: My Own List" in titles  # never built by plexlists: left alone
    assert len(plex.pls) == len(buildable(shows["tng"]))  # the rest, plus mine
    assert "No playlists to prune" in invoke("tng", "prune", "--yes")


def test_prune_asks_first(plex, config_dir) -> None:
    invoke("tng", "build", "borg", "--no-artwork")
    drop_borg(config_dir)
    result = CliRunner().invoke(cli.make_app(), ["tng", "prune"], input="n\n")
    assert "Delete 1 playlist(s)" in result.output
    assert len(plex.pls) == 1


def test_prune_forgets_playlists_deleted_in_plex(plex, config_dir) -> None:
    invoke("tng", "build", "borg", "--no-artwork")
    plex.pls.clear()
    drop_borg(config_dir)
    assert "No playlists to prune" in invoke("tng", "prune", "--yes")
    ids = (config_dir / "ids.json").read_text()
    assert "/tng/borg" not in ids


def test_prune_collections(plex, config_dir) -> None:
    invoke("tng", "build", "borg", "--collection", "--no-artwork")
    drop_borg(config_dir)
    assert "No playlists to prune" in invoke("tng", "prune", "--yes")  # not a playlist
    assert "Deleted 1 collection" in invoke("tng", "prune", "--collection", "--yes")
    assert plex.show.library_section.colls == []


def test_build_all_prune(plex, config_dir, shows) -> None:
    invoke("build-all", "--no-artwork")
    drop_borg(config_dir)
    out = invoke("build-all", "--no-artwork", "--prune", "--dry-run")
    assert "TNG: The Borg: would delete" in out
    assert any(p.title == "TNG: The Borg" for p in plex.pls)
    out = invoke("build-all", "--no-artwork")
    assert "delete" not in out  # only with --prune
    out = invoke("build-all", "--no-artwork", "--prune")
    assert "TNG: The Borg: deleted" in out
    assert len(plex.pls) == len(buildable(shows["tng"])) - 1
