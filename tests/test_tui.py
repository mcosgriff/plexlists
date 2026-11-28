import threading
from datetime import datetime
from pathlib import Path

import pytest
from textual.coordinate import Coordinate
from textual.widgets import DataTable, Input, RichLog, Static, Tree

from plexlists import config, tui
from plexlists.tui import ConfirmScreen, Nav, PlexlistsApp, ProgressScreen
from tests.fakeplex import FakeServer, buildable


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch, make_server, shows) -> FakeServer:
    srv: FakeServer = make_server(shows["tng"])
    monkeypatch.setattr(tui, "connect_session", lambda: tui.Session(srv))
    return srv


async def select(app: PlexlistsApp, pilot, nav: Nav) -> None:
    node = app.nodes[nav]
    if node.parent is not None and not node.parent.is_expanded:
        node.parent.expand()  # shows start collapsed
        await pilot.pause()
    app.query_one("#nav", Tree).move_cursor(node)
    await pilot.pause()


async def settle(app: PlexlistsApp, pilot) -> None:
    await app.workers.wait_for_complete()
    await pilot.pause()


def cell(app: PlexlistsApp, row: int, col: int) -> str:
    value = app.query_one("#table", DataTable).get_cell_at(Coordinate(row, col))
    return getattr(value, "plain", str(value))


async def test_starts_with_shows_and_playlists() -> None:
    app = PlexlistsApp()
    async with app.run_test(size=(140, 40)) as pilot:
        assert Nav("tng") in app.nodes and Nav("xfiles") in app.nodes
        assert Nav("tng", "borg") in app.nodes
        await select(app, pilot, Nav("tng", "borg"))
        table = app.query_one("#table", DataTable)
        assert table.row_count == 8
        assert cell(app, 7, 3) == "Star Trek: First Contact"
        assert "⚪ not logged in" in app.sub_title


async def test_show_view_lists_playlists_and_enter_opens_one() -> None:
    app = PlexlistsApp()
    async with app.run_test(size=(140, 40)) as pilot:
        await select(app, pilot, Nav("xfiles"))
        table = app.query_one("#table", DataTable)
        assert table.row_count == 11
        table.focus()
        await pilot.press("down", "enter")  # second row: monsters
        assert app.current == Nav("xfiles", "monsters")


async def test_check_marks_episodes(server) -> None:
    app = PlexlistsApp()
    async with app.run_test(size=(140, 40)) as pilot:
        await select(app, pilot, Nav("tng", "q"))
        await pilot.press("c")
        await settle(app, pilot)
        assert ("tng", "q") in app.results
        assert cell(app, 1, 5) == "✓"  # Hide and Q
        assert "all matched" in str(app.query_one("#summary", Static).render())
        assert server.pls == []  # checking never changes Plex
        assert "🟢 connected to TestServer" in app.sub_title
        log = "\n".join(line.text for line in app.query_one("#log", RichLog).lines)
        assert log.index("Connecting to Plex") < log.index("Connected to TestServer.")


async def test_build_whole_show_then_rebuild(server, shows) -> None:
    app = PlexlistsApp()
    async with app.run_test(size=(140, 40)) as pilot:
        await select(app, pilot, Nav("tng"))
        await pilot.press("b")
        await settle(app, pilot)
        keys = buildable(shows["tng"])
        assert len(server.pls) == len(keys)
        assert [app.actions[("tng", k)] for k in keys] == ["created"] * len(keys)
        assert app.actions[("tng", "top")] == "skipped"  # no IMDb data in tests
        await pilot.press("b")
        await settle(app, pilot)
        assert [app.actions[("tng", k)] for k in keys] == ["unchanged"] * len(keys)
        assert "unchanged" in cell(app, 0, 5)


async def test_missing_episode_shows_suggestion(server) -> None:
    for e in server.show.eps:
        if e.title == "Hollow Pursuits":
            e.title = "Hollow Persuits"
    app = PlexlistsApp()
    async with app.run_test(size=(160, 40)) as pilot:
        await select(app, pilot, Nav("tng", "holodeck"))
        await pilot.press("c")
        await settle(app, pilot)
        assert "missing" in cell(app, 2, 5) and "Hollow Persuits" in cell(app, 2, 5)
        label = app.nodes[Nav("tng", "holodeck")].label.plain
        assert "1✗" in label


async def test_remove_asks_first(server) -> None:
    app = PlexlistsApp()
    async with app.run_test(size=(140, 40)) as pilot:
        await select(app, pilot, Nav("tng", "borg"))
        await pilot.press("b")
        await settle(app, pilot)
        assert len(server.pls) == 1
        await pilot.press("x")
        await pilot.pause()
        assert isinstance(app.screen, ConfirmScreen)
        await pilot.press("enter")  # Cancel has focus by default
        await pilot.pause()
        assert len(server.pls) == 1
        await pilot.press("x")
        await pilot.pause()
        await pilot.click("#yes")
        await settle(app, pilot)
        assert server.pls == []
        assert app.actions[("tng", "borg")] == "removed"


async def test_posters_generated_then_confirm_replace(config_dir: Path) -> None:
    app = PlexlistsApp()
    async with app.run_test(size=(140, 40)) as pilot:
        await select(app, pilot, Nav("xfiles", "funny"))
        await pilot.press("p")
        await settle(app, pilot)
        poster = config_dir / "posters" / "xfiles" / "funny.jpg"
        assert poster.is_file()
        assert "poster: funny.jpg" in str(app.query_one("#summary", Static).render())
        await pilot.press("p")
        await pilot.pause()
        assert isinstance(app.screen, ConfirmScreen)


async def test_connection_error_is_reported(monkeypatch) -> None:
    def boom() -> tui.Session:
        raise tui.auth.AuthError("Not logged in. Run plexlists login first.")

    monkeypatch.setattr(tui, "connect_session", boom)
    app = PlexlistsApp()
    async with app.run_test(size=(140, 40)) as pilot:
        await select(app, pilot, Nav("tng", "borg"))
        await pilot.press("c")
        await settle(app, pilot)
        assert app.session is None
        assert ("tng", "borg") not in app.results
        assert app.sub_title.startswith("⚪")  # no saved login: nothing to be red about


async def test_reload_picks_up_new_user_show(config_dir: Path) -> None:
    app = PlexlistsApp()
    async with app.run_test(size=(140, 40)) as pilot:
        shows_dir = config_dir / "shows"
        shows_dir.mkdir(parents=True)
        (shows_dir / "ds9.toml").write_text(
            '[show]\ntitle = "Star Trek: Deep Space Nine"\nlabel = "DS9"\n'
            '[[playlists]]\nkey = "dominion"\nname = "Dominion War"\n'
            'episodes = [[2, "The Jem\'Hadar"]]\n'
        )
        await pilot.press("r")
        await pilot.pause()
        assert Nav("ds9", "dominion") in app.nodes


async def test_account_screen_opens() -> None:
    app = PlexlistsApp()
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.press("a")
        await pilot.pause()
        assert type(app.screen).__name__ == "AccountScreen"
        await pilot.press("escape")
        await pilot.pause()
        assert app.screen is app.screen_stack[0]


async def test_created_time_comes_from_plex_and_is_remembered(server, config_dir: Path) -> None:
    config.save_config({"server_id": server.machineIdentifier})
    app = PlexlistsApp()
    async with app.run_test(size=(160, 40)) as pilot:
        await select(app, pilot, Nav("tng"))
        assert app.times is None  # never asked this server
        assert cell(app, 1, 6) == "—"
        await select(app, pilot, Nav("tng", "borg"))
        await pilot.press("b")
        await settle(app, pilot)
        summary = str(app.query_one("#summary", Static).render())
        assert "created 2026-10-03 21:14" in summary
        await select(app, pilot, Nav("tng", "q"))
        assert "not in Plex" in str(app.query_one("#summary", Static).render())
        await select(app, pilot, Nav("tng"))
        assert cell(app, 1, 6) == "2026-10-03"

    again = PlexlistsApp()  # a new run shows the saved times before connecting
    async with again.run_test(size=(160, 40)) as pilot:
        await select(again, pilot, Nav("tng"))
        assert again.session is None
        assert cell(again, 1, 6) == "2026-10-03"
        assert cell(again, 0, 6) == "—"


async def test_playlist_shows_episode_details_from_plex(server) -> None:
    for e in server.show.eps:
        if e.title == "Q Who":
            e.seasonNumber, e.index = 2, 16
            e.originallyAvailableAt = datetime(1989, 5, 8)
            e.duration = 45 * 60 * 1000
            e.isPlayed = True
            e.summary = "Q flings the Enterprise into the path of the Borg."
    app = PlexlistsApp()
    async with app.run_test(size=(180, 40)) as pilot:
        await select(app, pilot, Nav("tng", "borg"))
        assert cell(app, 0, 2) == "—"  # not connected: nothing loaded unasked
        assert app.query_one("#detail", Static).has_class("hidden")
        await pilot.press("c")
        await settle(app, pilot)
        assert [cell(app, 0, c) for c in (1, 2)] == ["2", "16"]  # season, then episode
        assert [cell(app, 0, c) for c in (6, 7, 8)] == ["1989-05-08", "45m", "✓"]
        detail = app.query_one("#detail", Static)
        assert not detail.has_class("hidden")
        assert "path of the Borg" in str(detail.render())
        assert cell(app, 1, 8) == "▶ next"  # the first one left to watch
        assert cell(app, 2, 8) == "—"  # matched, not watched
        assert "1/8 watched" in str(app.query_one("#summary", Static).render())
        assert app.nodes[Nav("tng", "borg")].label.plain.endswith("✓  1/8")

        # Once connected, other playlists load their details when opened.
        await select(app, pilot, Nav("tng", "q"))
        await settle(app, pilot)
        assert ("tng", "q") in app.results
        assert cell(app, 2, 2) == "16"  # Q Who again
        await select(app, pilot, Nav("tng"))
        assert app.query_one("#detail", Static).has_class("hidden")
        assert cell(app, 1, 7) == "1/8"  # the Borg row of the show view


async def test_connects_on_startup_when_logged_in(server, shows) -> None:
    server.createPlaylist("TNG: The Borg", [])
    config.save_config({"client_id": "abc", "server_id": server.machineIdentifier})
    app = PlexlistsApp()
    async with app.run_test(size=(160, 40)) as pilot:
        await settle(app, pilot)
        assert app.session is not None
        assert app.sub_title == "🟢 connected to TestServer"  # the check has finished
        await select(app, pilot, Nav("tng"))
        assert cell(app, 1, 6) == "2026-10-03"  # playlist times were read from Plex
        # Every playlist was checked without being selected.
        assert {k for slug, k in app.results if slug == "tng"} == set(shows["tng"].playlists)
        assert "✓" in app.nodes[Nav("tng", "holodeck")].label.plain
        assert "all matched" in cell(app, 0, 5)
        assert "xfiles" in app.no_auto  # not on this server: skipped quietly
        assert app.nodes[Nav("xfiles")].label.plain == "The X-Files  (not in Plex)"
        assert app.nodes[Nav("tng")].label.plain == "Star Trek: TNG"
        await select(app, pilot, Nav("xfiles"))
        assert "not in your Plex library" in str(app.query_one("#summary", Static).render())
        assert not [k for k in app.results if k[0] == "xfiles"]


async def test_startup_connection_failure_turns_the_icon_red(monkeypatch) -> None:
    def boom() -> tui.Session:
        raise ConnectionError("server is asleep")

    monkeypatch.setattr(tui, "connect_session", boom)
    config.save_config({"client_id": "abc", "username": "me", "server_name": "TheLab"})
    app = PlexlistsApp()
    async with app.run_test(size=(160, 40)) as pilot:
        await settle(app, pilot)
        assert app.sub_title == "🔴 can't connect · me @ TheLab"
        await select(app, pilot, Nav("tng", "borg"))
        await settle(app, pilot)
        assert ("tng", "borg") not in app.results  # no retry on every playlist


async def test_header_shows_background_check_progress(server) -> None:
    app = PlexlistsApp()
    async with app.run_test(size=(160, 40)) as pilot:
        await pilot.press("c")
        await settle(app, pilot)
        app.set_scan((2, 7))
        assert app.sub_title == "🟢 connected to TestServer · checking shows 3/7…"
        app.set_scan(None)
        assert app.sub_title == "🟢 connected to TestServer"


async def test_filter_narrows_the_tree_and_finds_episodes() -> None:
    app = PlexlistsApp()
    async with app.run_test(size=(160, 40)) as pilot:
        box = app.query_one("#filter", Input)
        assert box.has_class("hidden")
        await pilot.press("slash", *"borg")
        await pilot.pause()
        assert box.value == "borg"  # typed letters go to the box, not to the key bindings
        assert Nav("tng", "borg") in app.nodes  # by playlist name
        assert Nav("tng", "binge") in app.nodes  # by episode title: I, Borg
        assert Nav("tng", "holodeck") not in app.nodes
        assert Nav("xfiles") not in app.nodes

        await pilot.press("enter")
        await select(app, pilot, Nav("tng", "binge"))
        table = app.query_one("#table", DataTable)
        assert cell(app, table.cursor_row, 3) == "I, Borg"  # jumps to the episode

        await pilot.press("slash", "escape")
        await pilot.pause()
        assert box.has_class("hidden") and box.value == ""
        assert Nav("xfiles", "funny") in app.nodes
        assert app.current == Nav("tng", "binge")  # the selection survives


async def test_view_poster_opens_the_image(monkeypatch, config_dir: Path) -> None:
    opened: list[str] = []
    monkeypatch.setattr(tui.typer, "launch", opened.append)
    app = PlexlistsApp()
    async with app.run_test(size=(160, 40)) as pilot:
        await select(app, pilot, Nav("xfiles", "funny"))
        await pilot.press("v")
        assert opened == []  # nothing to open yet
        await pilot.press("p")
        await settle(app, pilot)
        await pilot.press("v")
        assert opened == [str(config_dir / "posters" / "xfiles" / "funny.jpg")]


async def test_collapse_and_expand_all() -> None:
    app = PlexlistsApp()
    async with app.run_test(size=(160, 40)) as pilot:
        tree = app.query_one("#nav", Tree)
        assert not any(node.is_expanded for node in tree.root.children)  # how it starts
        await select(app, pilot, Nav("tng", "borg"))
        await pilot.press("z")
        await pilot.pause()
        assert not any(node.is_expanded for node in tree.root.children)
        assert app.current == Nav("tng")  # the playlist row is hidden, so its show is selected
        await pilot.press("z")
        await pilot.pause()
        assert all(node.is_expanded for node in tree.root.children)


async def test_login_shows_a_plex_auth_url(monkeypatch) -> None:
    # A real plex.tv URL: "#!?", %5B…%5D and "+" in it used to break Textual's markup.
    url = (
        "https://app.plex.tv/auth/#!?clientID=695b57b2&context%5Bdevice%5D%5Bproduct%5D="
        "plexlists&context%5Bdevice%5D%5BdeviceName%5D=plexlists+%28Mini%29&code=fwha1y"
    )
    approved = tui.threading.Event()
    monkeypatch.setattr(tui.config, "keyring_backend", lambda: ("keyring", ""))
    monkeypatch.setattr(tui.auth, "begin_login", lambda: tui.auth.PendingLogin("c", {}, None, url))

    def wait(_pending: object) -> None:
        approved.wait(5)
        raise tui.auth.AuthError("cancelled")

    monkeypatch.setattr(tui.auth, "wait_for_approval", wait)
    opened: list[str] = []
    monkeypatch.setattr(tui.typer, "launch", opened.append)
    app = PlexlistsApp()
    async with app.run_test(size=(140, 40)) as pilot:
        app.push_screen(tui.LoginScreen())
        await settle(app, pilot)
        msg = app.screen.query_one("#login-msg", Static)
        assert url in str(msg.render())
        assert opened == [url]
        approved.set()


async def test_film_rule_playlist_lists_the_films_you_have(
    monkeypatch, imdb_db: Path, config_dir: Path
) -> None:
    from tests.test_rules import _library, write_movies_file

    srv = _library(monkeypatch)
    monkeypatch.setattr(tui, "connect_session", lambda: tui.Session(srv))
    write_movies_file(config_dir, {"genres": ["Horror"], "years": [1980, 1989]})
    app = PlexlistsApp()
    async with app.run_test(size=(160, 40)) as pilot:
        await select(app, pilot, Nav("picks", "80s-horror"))
        table = app.query_one("#table", DataTable)
        assert table.row_count == 6  # every candidate, before Plex is asked
        await pilot.press("c")
        await settle(app, pilot)
        assert table.row_count == 4
        assert [cell(app, r, 3) for r in range(4)] == [
            "Friday the 13th",
            "The Shining",
            "The Evil Dead",
            "Predator",
        ]
        assert "4 items" in str(app.query_one("#summary", Static).render())


def summary(app: PlexlistsApp) -> str:
    return str(app.query_one("#summary", Static).render())


async def test_rule_playlist_without_data_says_press_i(config_dir: Path) -> None:
    app = PlexlistsApp()
    async with app.run_test(size=(160, 40)) as pilot:
        assert "needs IMDb data" in app.nodes[Nav("tng", "top")].label.plain
        await select(app, pilot, Nav("tng", "top"))
        assert "No IMDb data yet" in summary(app) and "Press i" in summary(app)
        assert app.query_one("#table", DataTable).row_count == 0
        await select(app, pilot, Nav("tng"))
        top = list(app.shows["tng"].playlists).index("top")
        assert cell(app, top, 2) == "—"  # items: unknown until there's data


async def test_imdb_update_from_the_app(mirror: Path, config_dir: Path) -> None:
    app = PlexlistsApp()
    async with app.run_test(size=(160, 40)) as pilot:
        await select(app, pilot, Nav("tng", "top"))
        await pilot.press("i")
        await pilot.pause()
        assert isinstance(app.screen, ConfirmScreen)
        assert "Download IMDb's ratings?" in app.screen.question
        await pilot.press("enter")  # Cancel has focus: nothing downloads
        await settle(app, pilot)
        assert tui.imdb.age_days() is None

        await pilot.press("i")
        await pilot.pause()
        await pilot.click("#yes")
        await settle(app, pilot)
        assert tui.imdb.age_days() is not None
        p = app.shows["tng"].playlists["top"]
        assert len(p.episodes) == 9  # every rated episode in the test data
        assert "needs IMDb data" not in app.nodes[Nav("tng", "top")].label.plain
        await select(app, pilot, Nav("tng", "top"))
        assert "Built from IMDb ratings" in summary(app)
        assert app.query_one("#table", DataTable).row_count == 9
        log = "\n".join(line.text for line in app.query_one("#log", RichLog).lines)
        assert "Downloading title.basics.tsv.gz" in log and "IMDb data updated" in log

        await pilot.press("i")
        await pilot.pause()
        assert "days old" in app.screen.detail  # an update, not a first download


async def test_imdb_update_failure_is_reported(mirror: Path, config_dir: Path) -> None:
    (mirror / "title.episode.tsv.gz").unlink()
    app = PlexlistsApp()
    async with app.run_test(size=(160, 40)) as pilot:
        await pilot.press("i")
        await pilot.pause()
        await pilot.click("#yes")
        await settle(app, pilot)
        log = "\n".join(line.text for line in app.query_one("#log", RichLog).lines)
        assert "Couldn't update IMDb data" in log
        assert tui.imdb.age_days() is None


async def test_custom_rule_is_described(imdb_db: Path, config_dir: Path) -> None:
    folder = config_dir / "shows"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "tng-best.toml").write_text(
        '[show]\ntitle = "Star Trek: The Next Generation"\nimdb = "tt0092455"\n'
        'label = "TNG best"\nprefix = "TNG: "\n'
        '[[playlists]]\nkey = "early"\nname = "Early Best"\ndescription = "My picks"\n'
        "rule = { top = 3, seasons = [1, 3] }\n"
    )
    app = PlexlistsApp()
    async with app.run_test(size=(160, 40)) as pilot:
        await select(app, pilot, Nav("tng-best", "early"))
        text = summary(app)
        assert "My picks" in text
        assert "Built from IMDb ratings: The 3 highest-rated episodes on IMDb, seasons 1–3" in text


def slow_download(gate: threading.Event):
    """A stand-in for imdb.download that reports progress until `gate` opens."""

    def download(name: str, folder: Path, progress=None) -> Path:
        for done in range(1, 10_000):
            if progress:
                progress(f"Downloading {name}.tsv.gz", done * 1_000_000, 300_000_000)
            if gate.wait(0.05):
                break
        raise OSError("stopped")  # never reached when Cancel works

    return download


async def test_imdb_update_shows_progress_and_can_be_cancelled(
    monkeypatch, config_dir: Path
) -> None:
    gate = threading.Event()
    monkeypatch.setattr(tui.imdb, "download", slow_download(gate))
    app = PlexlistsApp()
    async with app.run_test(size=(160, 40)) as pilot:
        await pilot.press("i")
        await pilot.pause()
        await pilot.click("#yes")
        for _ in range(50):  # until the first progress report arrives
            await pilot.pause(0.02)
            if isinstance(app.screen, ProgressScreen) and "MB" in str(
                app.screen.query_one("#progress-what", Static).render()
            ):
                break
        screen = app.screen
        assert isinstance(screen, ProgressScreen)
        text = str(screen.query_one("#progress-what", Static).render())
        assert "Downloading title.ratings.tsv.gz" in text and "of 300 MB" in text
        assert screen.query_one("#progress-bar", tui.ProgressBar).total == 300_000_000

        await pilot.click("#cancel")
        await settle(app, pilot)
        gate.set()
        assert not isinstance(app.screen, ProgressScreen)
        log = "\n".join(line.text for line in app.query_one("#log", RichLog).lines)
        assert "IMDb update cancelled" in log
        assert tui.imdb.age_days() is None
        assert not (config_dir / "imdb-download").exists()  # partial download removed


async def test_progress_dialog_closes_when_done(mirror: Path, config_dir: Path) -> None:
    app = PlexlistsApp()
    async with app.run_test(size=(160, 40)) as pilot:
        await pilot.press("i")
        await pilot.pause()
        await pilot.click("#yes")
        await settle(app, pilot)
        assert not isinstance(app.screen, ProgressScreen)
        assert tui.imdb.age_days() is not None


async def test_suggest_needs_imdb_data() -> None:
    app = PlexlistsApp()
    async with app.run_test(size=(160, 40)) as pilot:
        await pilot.press("s")
        await pilot.pause()
        assert not isinstance(app.screen, tui.SuggestScreen)
        assert any("press i" in n.message for n in app._notifications)


async def test_suggest_adds_the_chosen_show_files(
    monkeypatch: pytest.MonkeyPatch, imdb_db: Path, config_dir: Path, shows
) -> None:
    from tests import test_suggest

    srv = test_suggest.server(shows)
    monkeypatch.setattr(tui, "connect_session", lambda: tui.Session(srv))
    monkeypatch.setattr(tui.suggesting, "MIN_FILMS", 5)
    app = PlexlistsApp()
    async with app.run_test(size=(160, 40)) as pilot:
        await pilot.press("s")
        await settle(app, pilot)
        screen = app.screen
        assert isinstance(screen, tui.SuggestScreen)
        assert [s.slug for s in screen.found.shows] == ["space-patrol", "imdb-picks"]
        await pilot.press("a")  # untick all
        assert not screen.query_one("#suggestions", tui.SelectionList).selected
        await pilot.press("a", "down", "space")  # tick all, then untick IMDb Picks
        await pilot.click("#add")
        await settle(app, pilot)
        assert not isinstance(app.screen, tui.SuggestScreen)
        assert [p.name for p in (config_dir / "shows").iterdir()] == ["space-patrol.toml"]
        assert Nav("space-patrol", "season-best") in app.nodes
        assert app.current == Nav("space-patrol", "top")
        rule = app.shows["space-patrol"].playlists["season-best"].rule
        assert rule is not None and rule.owned
        log = "\n".join(line.text for line in app.query_one("#log", RichLog).lines)
        assert "Not suggested: Home Videos: not found on IMDb" in log

        await pilot.press("s")  # only IMDb Picks is left
        await settle(app, pilot)
        screen = app.screen
        assert isinstance(screen, tui.SuggestScreen)
        assert [s.slug for s in screen.found.shows] == ["imdb-picks"]
        await pilot.press("escape")
        await pilot.pause()
        assert len(list((config_dir / "shows").iterdir())) == 1
