"""Command-line interface.

plexlists shows                         # available shows
plexlists build-all                     # every show, e.g. from cron
plexlists <show> list | show | build | posters | poster | pull-posters | remove | prune
plexlists login | status | logout | paths | new | suggest | imdb
"""

import os
import socket
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from plexlists import __version__, auth, config
from plexlists.models import Show, discover
from plexlists.report import (
    entry_details,
    entry_status,
    match_summary,
    next_unwatched,
    playlist_size,
    result_lines,
    watched_progress,
)
from plexlists.service import ApplyResult, MatchResult, Session, ShowNotFoundError
from plexlists.sync import find_image

console = Console()
err_console = Console(stderr=True)

CONTEXT = {"help_option_names": ["-h", "--help"]}


def hours(minutes: int) -> str:
    return f"~{round(minutes / 60)}h"


def fail(exc: Exception | str) -> typer.Exit:
    err_console.print(f"[red]{exc}[/red]")
    return typer.Exit(1)


def connect_plex(url: str | None, token: str | None) -> Any:
    """Connect or exit with a readable error. Tests replace this function."""
    try:
        return auth.connect(url, token, warn=lambda m: err_console.print(f"[yellow]{m}[/yellow]"))
    except auth.AuthError as exc:
        raise fail(exc) from None
    except Exception as exc:
        raise fail(f"Couldn't connect to Plex: {type(exc).__name__}: {escape(str(exc))}") from None


def connect_user(plex: Any, user: str) -> Any:
    """Connect to the same server as another user, or exit. Tests replace this function."""
    try:
        return auth.connect_as(plex, user)
    except auth.AuthError as exc:
        raise fail(exc) from None
    except Exception as exc:
        raise fail(
            f"Couldn't connect as {escape(user)}: {type(exc).__name__}: {escape(str(exc))}"
        ) from None


def sessions_for(plex: Any, users: list[str] | None) -> list[tuple[str | None, Session]]:
    """(user, session) to act on: you (None) by default, otherwise each named user."""
    if not users:
        return [(None, Session(plex))]
    return [(u, Session(connect_user(plex, u), owner=u)) for u in users]


def print_result(show: Show, result: MatchResult, out: ApplyResult) -> None:
    for line in result_lines(show, result, out):
        console.print(line)


# --------------------------------------------------------------------- shared options

UrlOpt = Annotated[
    str | None,
    typer.Option(
        envvar=["PLEX_URL", "PLEXAPI_AUTH_SERVER_BASEURL"],
        help="Connect to this server URL instead of discovering it from your account. "
        "Prefer the https://….plex.direct:32400 address.",
        show_default=False,
        rich_help_panel="Plex connection",
    ),
]
TokenOpt = Annotated[
    str | None,
    typer.Option(
        envvar=["PLEX_TOKEN", "PLEXAPI_AUTH_SERVER_TOKEN"],
        help="Legacy Plex token to use instead of [cyan]login[/cyan] (requires --url). "
        "Not recommended: it never expires, and on the command line it's visible to "
        "other processes.",
        show_default=False,
        rich_help_panel="Plex connection",
    ),
]
AllOpt = Annotated[bool, typer.Option("--all", "-a", help="Every playlist instead of naming them.")]
CollectionOpt = Annotated[
    bool,
    typer.Option(
        "--collection",
        "-c",
        help="Work with collections in the show's library instead of playlists. Every "
        "user of the server sees a collection; films from a movie library are left out "
        "(for a movies file, the collection goes in the movie library that has its films).",
    ),
]
PlexOpt = Annotated[
    bool,
    typer.Option(
        "--plex",
        "-p",
        help="Connect to Plex and add what it knows: matches, dates and watched status.",
    ),
]
UsersOpt = Annotated[
    list[str] | None,
    typer.Option(
        "--user",
        "-u",
        help="Act on this user's playlists instead of yours: a managed or shared user of "
        "your Plex account. Repeat for several. Only the server's owner can do this.",
        show_default=False,
    ),
]
PostersOpt = Annotated[
    Path | None,
    typer.Option(
        "--posters-dir",
        help="Folder of poster/art images named by playlist key "
        "[dim](default: <config dir>/posters/<show>)[/dim].",
        file_okay=False,
        show_default=False,
    ),
]


# --------------------------------------------------------------------- per-show commands


def title_env(show: Show) -> str:
    return f"PLEXLISTS_{show.slug.upper().replace('-', '_')}_TITLE"


def not_found(show: Show, exc: ShowNotFoundError) -> typer.Exit:
    hint = (
        ""
        if show.movies
        else f" Pass --show-title or set {title_env(show)} to the title Plex shows."
    )
    return fail(escape(str(exc)) + hint)


def make_show_app(show: Show) -> typer.Typer:
    keys_help = ", ".join(show.playlists)
    app = typer.Typer(
        help=f"Playlists for [bold]{escape(show.title)}[/bold] ({len(show.playlists)} playlists).",
        no_args_is_help=True,
        rich_markup_mode="rich",
        context_settings=CONTEXT,
    )

    def resolve(keys: list[str] | None, all_: bool) -> list[str]:
        keys = list(show.playlists) if all_ else (keys or [])
        if not keys:
            raise typer.BadParameter("Name one or more playlists, or use --all.")
        bad = [k for k in keys if k not in show.playlists]
        if bad:
            raise typer.BadParameter(
                f"Unknown playlist(s): {', '.join(bad)}. Run `plexlists {show.slug} list`."
            )
        return keys

    def complete_keys(incomplete: str) -> list[tuple[str, str]]:
        return [(k, p.name) for k, p in show.playlists.items() if k.startswith(incomplete)]

    KeysArg = Annotated[  # noqa: N806  (type alias)
        list[str] | None,
        typer.Argument(
            help=f"One or more playlist keys: {keys_help}. Omit when using --all.",
            autocompletion=complete_keys,
            show_default=False,
        ),
    ]

    ShowTitleOpt = Annotated[  # noqa: N806  (type alias)
        str,
        typer.Option(
            envvar=title_env(show),
            help="The show's title as it appears in your Plex TV library.",
            rich_help_panel="Plex connection",
        ),
    ]

    def plex_session(url: str | None, token: str | None, show_title: str) -> Session:
        """A session that has found this show, or exit with a readable error."""
        with console.status("Connecting to Plex..."):
            session = Session(connect_plex(url, token))
            try:
                session.library(show, show_title)
            except ShowNotFoundError as exc:
                raise not_found(show, exc) from None
        return session

    @app.command("list")
    def list_cmd(
        plex: PlexOpt = False,
        show_title: ShowTitleOpt = show.title,
        url: UrlOpt = None,
        token: TokenOpt = None,
    ) -> None:
        """
        Show this show's playlists.

        Each playlist's key (what you pass to the other commands), its name in
        Plex, item count, approximate runtime, whether a poster image exists, and
        a short description. Doesn't need a Plex connection, unless you pass
        --plex: that adds how each playlist matches your library, when it was
        created in Plex and how much of it you've watched.
        """
        folder = config.posters_dir(show.slug)
        session = plex_session(url, token, show_title) if plex else None
        times = session.playlist_times() if session else {}
        t = Table(title=f"{escape(show.label)} playlists")
        t.add_column("Key", style="bold cyan")
        t.add_column("Name in Plex")
        t.add_column("Items", justify="right")
        t.add_column("Runtime", justify="right")
        t.add_column("Poster", justify="center")
        if session:
            t.add_column("Matches")
            t.add_column("Created")
            t.add_column("Watched", justify="right")
        t.add_column("About", style="dim")
        for k, p in show.playlists.items():
            result = session.match(show, k, show_title) if session else None
            size = playlist_size(show, k, result)
            row = [
                k,
                escape(show.plex_name(k)),
                str(size[0]) if size else "[dim]—[/dim]",
                hours(size[1]) if size else "[dim]—[/dim]",
                "✓" if find_image(folder, k) else "[dim]—[/dim]",
            ]
            if session and result is not None:
                made = times.get(show.plex_name(k))
                row += [
                    match_summary(result),
                    f"{made.created:%Y-%m-%d}" if made and made.created else "[dim]—[/dim]",
                    "{}/{}".format(*watched_progress(result)),
                ]
            t.add_row(*row, escape(p.description))
        console.print(t)

    @app.command("show")
    def show_cmd(
        key: Annotated[
            str,
            typer.Argument(
                help=f"Playlist key. One of: {keys_help}.",
                autocompletion=complete_keys,
                show_default=False,
            ),
        ],
        plex: PlexOpt = False,
        show_title: ShowTitleOpt = show.title,
        url: UrlOpt = None,
        token: TokenOpt = None,
    ) -> None:
        """
        List the episodes in a playlist, in viewing order with notes.

        Doesn't need a Plex connection, unless you pass --plex: that adds each
        entry's match in your library, its episode number, air date, length and
        whether you've watched it, and marks the next one to watch.
        """
        k = resolve([key], False)[0]
        p = show.playlists[k]
        result = plex_session(url, token, show_title).match(show, k, show_title) if plex else None
        # A film rule's match keeps only the films Plex has, so rows follow the result.
        rows = [(r.ep, r) for r in result.entries] if result else [(e, None) for e in p.episodes]
        minutes = sum(show.minutes(e) for e, _ in rows)
        t = Table(title=f"{escape(show.plex_name(k))} — {len(rows)} items, {hours(minutes)}")
        t.add_column("#", justify="right", style="dim")
        t.add_column("Year" if show.movies else "S", justify="right")
        if result:
            t.add_column("E", justify="right")
        t.add_column("Title", style="bold")
        t.add_column("Note", style="dim")
        if result:
            for name in ("In Plex", "Aired", "Length", "Watched"):
                t.add_column(name)
        up_next = next_unwatched(result) if result else None
        for i, (e, entry) in enumerate(rows, 1):
            row = [
                str(i),
                (str(show.films[e.film].year) if show.movies else "film")
                if e.film
                else str(e.season),
                escape(show.display(e)),
                escape(e.note),
            ]
            if entry is not None:
                d = entry_details(entry)
                info = [d.aired, d.length, d.watched] if d else [""] * 3
                if i - 1 == up_next:
                    info[2] = "[bold]▶ next[/bold]"
                row.insert(2, (d.number if d else "") or "[dim]—[/dim]")
                row += [entry_status(show, entry), *(v or "[dim]—[/dim]" for v in info)]
            t.add_row(*row)
        console.print(t)
        if p.rule and p.rule.from_library and not result:
            console.print(
                "[dim]That's everything on IMDb that qualifies: the playlist holds only what "
                "you have. Add --plex to see which.[/dim]"
            )
        if result:
            watched, total = watched_progress(result)
            console.print(f"{match_summary(result)} · {watched}/{total} watched")

    @app.command()
    def build(
        keys: KeysArg = None,
        all_: AllOpt = False,
        dry_run: Annotated[
            bool,
            typer.Option(
                "--dry-run",
                "-n",
                help="Report matches and what would change, without changing Plex.",
            ),
        ] = False,
        posters_dir: PostersOpt = None,
        no_artwork: Annotated[
            bool, typer.Option("--no-artwork", help="Don't upload posters or background art.")
        ] = False,
        force_artwork: Annotated[
            bool,
            typer.Option(
                "--force-artwork",
                help="Re-upload posters and art even if unchanged (e.g. after picking a "
                "different poster in Plex Web).",
            ),
        ] = False,
        show_title: Annotated[
            str,
            typer.Option(
                envvar=title_env(show),
                help="The show's title as it appears in your Plex TV library.",
                rich_help_panel="Plex connection",
            ),
        ] = show.title,
        users: UsersOpt = None,
        collection: CollectionOpt = False,
        url: UrlOpt = None,
        token: TokenOpt = None,
    ) -> None:
        """
        Create or update playlists in Plex.

        Matches each playlist's episodes by title (and any films in your movie
        libraries), then creates the playlist or updates an existing one in place:
        adds, removes and reorders items without recreating it, so its poster and
        art stay. Unchanged playlists aren't touched.

        Also uploads [bold]<key>.jpg[/bold] / [bold]<key>-art.jpg[/bold] from the posters
        folder when they're new or changed. Episodes that can't be found are listed
        with the closest titles in your library.
        """
        keys = resolve(keys, all_)
        if collection and users:
            raise typer.BadParameter("A collection is shared by every user: drop --user.")

        with console.status("Connecting to Plex..."):
            targets = sessions_for(connect_plex(url, token), users)

        total_missing = 0
        for user, session in targets:
            if user:
                console.print(f"\n[bold]For {escape(user)}[/bold]")
            try:
                session.library(show, show_title)
            except ShowNotFoundError as exc:
                raise not_found(show, exc) from None
            existing = session.existing_playlists()
            for key in keys:
                result = session.match(show, key, show_title)
                total_missing += len(result.missing)
                if collection:
                    out = session.apply_collection(
                        show,
                        result,
                        title=show_title,
                        dry_run=dry_run,
                        artwork=not no_artwork,
                        force_artwork=force_artwork,
                        posters_dir=posters_dir,
                    )
                else:
                    out = session.apply(
                        show,
                        result,
                        dry_run=dry_run,
                        artwork=not no_artwork,
                        force_artwork=force_artwork,
                        posters_dir=posters_dir,
                        existing=existing,
                    )
                print_result(show, result, out)

        if total_missing:
            src = show.source or f"{show.slug}.toml"
            console.print(
                "\n[dim]Missing episodes usually mean Plex titled them differently, or they're "
                f"from seasons you don't have. To fix titles, edit {escape(str(src))} "
                f"(or copy it to {escape(str(config.user_shows_dir()))}/ and edit that).[/dim]"
            )

    @app.command()
    def posters(
        keys: KeysArg = None,
        all_: AllOpt = False,
        posters_dir: PostersOpt = None,
        force: Annotated[
            bool,
            typer.Option("--force", "-f", help="Overwrite existing images, including your own."),
        ] = False,
        plain: Annotated[
            bool,
            typer.Option("--plain", help="Don't use artwork from Plex: text on a gradient only."),
        ] = False,
        no_art: Annotated[
            bool, typer.Option("--no-art", help="Don't write background art, only posters.")
        ] = False,
        show_title: Annotated[
            str,
            typer.Option(
                envvar=title_env(show),
                help="The show's title as it appears in your Plex TV library.",
                rich_help_panel="Plex connection",
            ),
        ] = show.title,
        url: UrlOpt = None,
        token: TokenOpt = None,
    ) -> None:
        """
        Generate title-card posters.

        Writes a square [bold]<key>.jpg[/bold] to the posters folder: the playlist name,
        description and runtime over artwork from your Plex library. The artwork is
        the playlist's [bold]poster_from[/bold] in the show file (an episode title, a film
        key or "show"), otherwise the still of its first episode. With --plain, or
        when Plex can't be reached, the background is a gradient in the show's colors.

        The same artwork, without the text, is also saved as the 16:9 background
        [bold]<key>-art.jpg[/bold] if the playlist doesn't have one (or with --force).

        Playlists that already have an image are skipped unless you pass --force,
        so your own artwork is safe. Run [cyan]build[/cyan] afterwards to upload them.
        """
        from plexlists.posters import import_image, render_poster

        keys = resolve(keys, all_)
        folder = posters_dir or config.posters_dir(show.slug)
        todo = []
        for k in keys:
            img = find_image(folder, k)
            if img and not force:
                console.print(f"[dim]skip {k} ({img.name} exists)[/dim]")
            else:
                todo.append(k)

        session = None
        if todo and not plain:
            try:
                with console.status("Connecting to Plex..."):
                    session = Session(connect_plex(url, token))
                    session.library(show, show_title)
            except (typer.Exit, ShowNotFoundError) as exc:
                if isinstance(exc, ShowNotFoundError):
                    err_console.print(f"[red]{escape(str(exc))}[/red]")
                session = None
                err_console.print("[yellow]Writing plain title cards instead.[/yellow]")

        for k in todo:
            backdrop, note = None, ""
            if session is not None:
                try:
                    backdrop = session.backdrop(show, k, show_title)
                    note = "" if backdrop else " [dim](no artwork in Plex: plain)[/dim]"
                except Exception as exc:
                    note = f" [yellow](artwork failed: {type(exc).__name__}: plain)[/yellow]"
            render_poster(show, k, folder / f"{k}.jpg", backdrop=backdrop)
            console.print(f"[green]wrote[/green] {escape(str(folder / (k + '.jpg')))}{note}")
            if backdrop and not no_art and (force or not find_image(folder, f"{k}-art")):
                import_image(backdrop, folder / f"{k}-art.jpg", art=True)
                console.print(f"[green]wrote[/green] {escape(str(folder / (k + '-art.jpg')))}")
        if todo:
            target = "--all" if all_ else " ".join(keys)
            console.print(
                f"\nRun [cyan]plexlists {show.slug} build {target}[/cyan] to upload them."
            )

    @app.command("pull-posters")
    def pull_posters(
        keys: KeysArg = None,
        all_: AllOpt = False,
        posters_dir: PostersOpt = None,
        force: Annotated[
            bool, typer.Option("--force", "-f", help="Replace images in the posters folder.")
        ] = False,
        url: UrlOpt = None,
        token: TokenOpt = None,
    ) -> None:
        """
        Save posters and art you chose in Plex into the posters folder.

        If you picked or uploaded a playlist's artwork in Plex itself, this copies it
        to [bold]<key>.jpg[/bold] / [bold]<key>-art.jpg[/bold] so it's kept with your other
        posters and can be uploaded to another server. Plex's automatic collage
        isn't saved.
        """
        keys = resolve(keys, all_)
        folder = posters_dir or config.posters_dir(show.slug)
        with console.status("Connecting to Plex..."):
            session = Session(connect_plex(url, token))
            existing = session.existing_playlists()
        for k in keys:
            try:
                lines = session.pull_artwork(show, k, folder, force=force, existing=existing)
            except Exception as exc:
                lines = [f"[yellow]failed: {escape(f'{type(exc).__name__}: {exc}')}[/yellow]"]
            console.print(f"[bold]{escape(show.plex_name(k))}[/bold]: {', '.join(lines)}")

    @app.command()
    def poster(
        key: Annotated[
            str,
            typer.Argument(
                help=f"Playlist key: {keys_help}.",
                autocompletion=complete_keys,
                show_default=False,
            ),
        ],
        source: Annotated[
            str, typer.Argument(help="An image file or an http(s) URL.", show_default=False)
        ],
        art: Annotated[
            bool,
            typer.Option("--art", help="Use it as the 16:9 background art, not the poster."),
        ] = False,
        posters_dir: PostersOpt = None,
        force: Annotated[
            bool, typer.Option("--force", "-f", help="Replace an image that's already there.")
        ] = False,
    ) -> None:
        """
        Use your own image as a playlist's poster or background art.

        Crops the image from its center to a square (or to 16:9 with --art), resizes
        it and saves it under the right name in the posters folder. Run
        [cyan]build[/cyan] afterwards to upload it.
        """
        from PIL import UnidentifiedImageError

        from plexlists.posters import import_image, read_source

        (key,) = resolve([key], False)
        folder = posters_dir or config.posters_dir(show.slug)
        stem = f"{key}-art" if art else key
        old = find_image(folder, stem)
        if old and not force:
            raise fail(f"{escape(str(old))} already exists. Pass --force to replace it.")
        try:
            import_image(read_source(source), folder / f"{stem}.jpg", art=art)
        except UnidentifiedImageError:
            raise fail(f"{escape(source)} isn't an image Pillow can read.") from None
        except (OSError, ValueError) as exc:
            raise fail(f"Couldn't read {escape(source)}: {escape(str(exc))}") from None
        console.print(f"[green]wrote[/green] {escape(str(folder / (stem + '.jpg')))}")
        console.print(f"Run [cyan]plexlists {show.slug} build {key}[/cyan] to upload it.")

    @app.command()
    def remove(
        keys: KeysArg = None,
        all_: AllOpt = False,
        yes: Annotated[
            bool, typer.Option("--yes", "-y", help="Don't ask for confirmation.")
        ] = False,
        users: UsersOpt = None,
        collection: CollectionOpt = False,
        show_title: Annotated[
            str,
            typer.Option(
                envvar=title_env(show),
                help="The show's title as it appears in your Plex TV library.",
                rich_help_panel="Plex connection",
            ),
        ] = show.title,
        url: UrlOpt = None,
        token: TokenOpt = None,
    ) -> None:
        """
        Delete playlists from Plex.

        Only touches the playlists (or, with --collection, collections in the show's
        library) that plexlists built for these keys, or failing that, ones whose
        name exactly matches. Episodes and watch history aren't affected.
        """
        keys = resolve(keys, all_)
        if collection and users:
            raise typer.BadParameter("A collection is shared by every user: drop --user.")
        kind = "collection" if collection else "playlist"
        targets: list[tuple[str | None, Session, str, Any]] = []
        with console.status("Connecting to Plex..."):
            for user, session in sessions_for(connect_plex(url, token), users):
                if collection:
                    try:
                        found = session.find_collections(show, keys, show_title)
                    except ShowNotFoundError as exc:
                        raise fail(escape(str(exc))) from None
                else:
                    found = session.find_playlists(show, keys)
                targets += [(user, session, k, obj) for k, obj in found]
        if not targets:
            console.print(f"None of those {kind}s exist in Plex.")
            return
        confirm_delete(show, targets, kind, collection, yes)

    @app.command()
    def prune(
        yes: Annotated[
            bool, typer.Option("--yes", "-y", help="Don't ask for confirmation.")
        ] = False,
        users: UsersOpt = None,
        collection: CollectionOpt = False,
        show_title: Annotated[
            str,
            typer.Option(
                envvar=title_env(show),
                help="The show's title as it appears in your Plex TV library.",
                rich_help_panel="Plex connection",
            ),
        ] = show.title,
        url: UrlOpt = None,
        token: TokenOpt = None,
    ) -> None:
        """
        Delete playlists that are no longer in the show file.

        When you take a playlist out of the show file, the one plexlists built in
        Plex stays until you prune it. Only playlists plexlists built are
        considered, so ones you made yourself are never touched. Lists them and
        asks first.
        """
        if collection and users:
            raise typer.BadParameter("A collection is shared by every user: drop --user.")
        kind = "collection" if collection else "playlist"
        targets: list[tuple[str | None, Session, str, Any]] = []
        with console.status("Connecting to Plex..."):
            for user, session in sessions_for(connect_plex(url, token), users):
                try:
                    found = session.orphans(show, collection=collection, title=show_title)
                except ShowNotFoundError as exc:
                    raise fail(escape(str(exc))) from None
                targets += [(user, session, k, obj) for k, obj in found]
        if not targets:
            console.print(f"No {kind}s to prune: every one plexlists built is in the show file.")
            return
        confirm_delete(show, targets, kind, collection, yes)

    return app


def confirm_delete(
    show: Show,
    targets: list[tuple[str | None, Session, str, Any]],
    kind: str,
    collection: bool,
    yes: bool,
) -> None:
    """List what's about to be deleted, ask (unless `yes`), then delete it."""
    for user, _, _, obj in targets:
        owner = f" [dim]for {escape(user)}[/dim]" if user else ""
        count = obj.childCount if collection else obj.leafCount
        console.print(f"  • {escape(obj.title)} [dim]({count} items)[/dim]{owner}")
    if not yes and not typer.confirm(f"Delete {len(targets)} {kind}(s) from Plex?"):
        raise typer.Abort()
    for _, session, key, obj in targets:
        session.delete(show, key, obj, collection)
    console.print(f"[green]Deleted {len(targets)} {kind}(s).[/green]")


# --------------------------------------------------------------------- IMDb data


def make_imdb_app() -> typer.Typer:
    from plexlists import imdb

    app = typer.Typer(
        help="IMDb's public data, for playlists built by rules (top-rated episodes, film rules).",
        rich_markup_mode="rich",
        no_args_is_help=True,
        context_settings=CONTEXT,
    )

    @app.command("update")
    def update(
        force: Annotated[
            bool, typer.Option("--force", "-f", help="Rebuild even if the data is recent.")
        ] = False,
        max_age: Annotated[
            float,
            typer.Option(help="Only download if the local data is older than this many days."),
        ] = imdb.MAX_AGE_DAYS,
    ) -> None:
        """
        Download IMDb's datasets and build the local database.

        Downloads about 300 MB from datasets.imdbws.com (IMDb's data for personal,
        non-commercial use) and keeps the rated titles in
        [bold]<config dir>/imdb.sqlite[/bold]. Skips the download if the data is
        newer than --max-age days, so it's safe to run from cron before build-all.
        """
        from rich.progress import BarColumn, DownloadColumn, Progress, TextColumn

        with Progress(
            TextColumn("{task.description}"), BarColumn(), DownloadColumn(), console=console
        ) as bar:
            task = bar.add_task("IMDb", total=None)

            def progress(what: str, done: int, total: int) -> None:
                bar.update(task, description=what, completed=done, total=total or None)

            try:
                rebuilt = imdb.update(force=force, max_age=max_age, progress=progress)
            except (OSError, ValueError) as exc:
                raise fail(f"Couldn't update IMDb data: {escape(str(exc))}") from None
        if rebuilt:
            console.print(f"[green]IMDb data updated:[/green] {escape(str(imdb.db_file()))}")
        else:
            age = imdb.age_days() or 0
            console.print(f"IMDb data is {age:.1f} days old; not updating (--force to rebuild).")

    @app.command("status")
    def status() -> None:
        """Show whether IMDb data is downloaded, and how old it is."""
        age = imdb.age_days()
        if age is None:
            console.print("No IMDb data yet: run [cyan]plexlists imdb update[/cyan].")
            return
        size = imdb.db_file().stat().st_size / 1e6
        console.print(f"{escape(str(imdb.db_file()))}: {age:.1f} days old, {size:.0f} MB")

    return app


# --------------------------------------------------------------------- root app

APP_HELP = """
Build curated TV show playlists in your Plex library.

Run [cyan]plexlists[/cyan] with no command for the interactive app, or use the commands
below for scripting.

Episodes are matched by [bold]title[/bold], not SxxEyy numbers, so DVD vs. aired order
doesn't matter, and two-parters work as separate parts or one combined file.
Rebuilding updates playlists [bold]in place[/bold], so custom posters survive.

Shows are TOML files: built-in ones ship with plexlists, and you can add your
own to [cyan]<config dir>/shows/[/cyan]. See [cyan]plexlists new[/cyan] and
[cyan]plexlists paths[/cyan].
"""

APP_EPILOG = """
[bold]Getting started[/bold]

  plexlists login                      [dim]# once: approve this device in Plex[/dim]
  plexlists shows                      [dim]# what's available[/dim]
  plexlists tng build --all --dry-run  [dim]# check which episodes match[/dim]
  plexlists tng posters --all          [dim]# optional: generate title-card posters[/dim]
  plexlists tng build --all

[bold]Environment variables[/bold] (all optional)

  [bold]PLEX_URL[/bold] / [bold]PLEX_TOKEN[/bold]           server URL / legacy token
                                  instead of login
  [bold]PLEXLISTS_<SHOW>_TITLE[/bold]          show title in Plex, e.g. PLEXLISTS_TNG_TITLE
  [bold]PLEXLISTS_CONFIG_DIR[/bold]            use a different config directory
"""


def version_callback(value: bool) -> None:
    if value:
        console.print(f"plexlists {__version__}")
        raise typer.Exit()


def make_app() -> typer.Typer:
    shows, errors = discover(config.user_shows_dir())

    app = typer.Typer(
        help=APP_HELP,
        epilog=APP_EPILOG,
        rich_markup_mode="rich",
        no_args_is_help=False,
        context_settings=CONTEXT,
    )

    @app.callback(invoke_without_command=True)
    def root(
        ctx: typer.Context,
        version: Annotated[
            bool | None,
            typer.Option(
                "--version",
                "-V",
                callback=version_callback,
                is_eager=True,
                help="Show the version and exit.",
            ),
        ] = None,
    ) -> None:
        if config.import_legacy_login():
            err_console.print(
                "[dim]Imported your login from xfiles.py; no need to log in again.[/dim]"
            )
        if ctx.invoked_subcommand is None:
            from plexlists.tui import run

            run()  # the TUI reports show file errors itself
            raise typer.Exit()
        for e in errors:
            err_console.print(f"[yellow]Skipping show file: {escape(e)}[/yellow]")

    for slug, show in shows.items():
        app.add_typer(make_show_app(show), name=slug, rich_help_panel="Shows")

    @app.command("build-all", rich_help_panel="General")
    def build_all(
        dry_run: Annotated[
            bool,
            typer.Option(
                "--dry-run", "-n", help="Report what would change, without changing Plex."
            ),
        ] = False,
        no_artwork: Annotated[
            bool, typer.Option("--no-artwork", help="Don't upload posters or background art.")
        ] = False,
        quiet: Annotated[
            bool,
            typer.Option(
                "--quiet", "-q", help="Only print playlists that changed or have problems."
            ),
        ] = False,
        prune: Annotated[
            bool,
            typer.Option(
                "--prune",
                help="Also delete playlists plexlists built that are no longer in a show file.",
            ),
        ] = False,
        url: UrlOpt = None,
        token: TokenOpt = None,
    ) -> None:
        """
        Build every playlist of every show your server has.

        Meant for a schedule (cron, launchd): playlists fill in as you add seasons.
        Shows that aren't in your Plex library are skipped. Exits with status 1 if
        a playlist couldn't be built, so a scheduler can report it. Missing episodes
        alone aren't a failure.

        With --prune, playlists you've taken out of a show file are deleted without
        asking (only ones plexlists built; see [cyan]plexlists <show> prune[/cyan]).
        """
        from plexlists import imdb

        session = Session(connect_plex(url, token))
        existing = session.existing_playlists()
        failed = no_imdb = 0
        have_imdb = imdb.age_days() is not None
        for show in shows.values():
            title = os.environ.get(title_env(show), show.title)
            for key, pl in session.orphans(show) if prune else []:
                try:
                    if not dry_run:
                        session.delete(show, key, pl)
                        existing.pop(pl.title, None)
                except Exception as exc:
                    failed += 1
                    err_console.print(
                        f"[red]{escape(pl.title)}: couldn't delete: "
                        f"{escape(f'{type(exc).__name__}: {exc}')}[/red]"
                    )
                    continue
                verb = "would delete" if dry_run else "deleted"
                console.print(f"[bold]{escape(pl.title)}[/bold]: {verb} (not in the show file)")
            try:
                session.library(show, title)
            except ShowNotFoundError:
                if not quiet:
                    console.print(f"[dim]{escape(show.title)}: not in your Plex library[/dim]")
                continue
            for key, p in show.playlists.items():
                if p.rule and not have_imdb:
                    no_imdb += 1  # no IMDb data, so nothing to build: hinted at below
                    continue
                try:
                    result = session.match(show, key, title)
                    out = session.apply(
                        show, result, dry_run=dry_run, artwork=not no_artwork, existing=existing
                    )
                except Exception as exc:
                    failed += 1
                    err_console.print(
                        f"[red]{escape(show.plex_name(key))}: "
                        f"{escape(f'{type(exc).__name__}: {exc}')}[/red]"
                    )
                    continue
                failed += bool(out.artwork_error)
                changed = out.action != "unchanged" or out.artwork or out.artwork_error
                if not quiet or changed or result.missing:
                    print_result(show, result, out)
        if no_imdb and not quiet:
            console.print(
                f"[dim]{no_imdb} playlist(s) are built from IMDb ratings: run "
                "[cyan]plexlists imdb update[/cyan] to build them too.[/dim]"
            )
        if failed:
            raise fail(f"{failed} playlist(s) had errors.")

    app.add_typer(make_imdb_app(), name="imdb", rich_help_panel="General")

    @app.command(rich_help_panel="General")
    def suggest(
        dry_run: Annotated[
            bool,
            typer.Option("--dry-run", "-n", help="List the suggestions without writing them."),
        ] = False,
        movies: Annotated[
            bool,
            typer.Option("--movies/--no-movies", help="Also suggest a movies file of film rules."),
        ] = True,
        yes: Annotated[bool, typer.Option("--yes", "-y", help="Don't ask first.")] = False,
        url: UrlOpt = None,
        token: TokenOpt = None,
    ) -> None:
        """
        Suggest show files for what's in your Plex libraries, from IMDb's ratings.

        Each TV show without a show file gets one with its top-rated episodes and
        each season's best; your films get [bold]imdb-picks[/bold]: best rated, by
        decade and by genre. Writes them to [bold]<config dir>/shows/[/bold] and
        changes nothing in Plex: preview them with [cyan]show[/cyan], delete any
        you don't want, and build the rest. Needs [cyan]plexlists imdb update[/cyan].
        """
        from plexlists import imdb
        from plexlists import suggest as suggesting

        db = imdb.open_db()
        if db is None:
            raise fail("No IMDb data yet: run `plexlists imdb update` first.")
        plex = connect_plex(url, token)
        try:
            with console.status("Reading your Plex libraries…"):
                found = suggesting.suggest(plex, db, shows, movies=movies)
        finally:
            db.close()
        for s in found.skipped:
            console.print(f"[dim]Skipping {escape(s.title)}: {escape(s.why)}[/dim]")
        if not found.shows:
            console.print(
                f"Nothing to suggest: {found.covered} show(s) in Plex already have a show file."
            )
            return
        t = Table(title="Suggested show files")
        t.add_column("Show", style="bold cyan")
        t.add_column("Title")
        t.add_column("Playlists")
        t.add_column("Based on", style="dim")
        for s in found.shows:
            t.add_row(s.slug, escape(s.title), escape(", ".join(s.playlists)), escape(s.detail))
        console.print(t)
        if dry_run:
            return
        if not yes and not typer.confirm(
            f"Write {len(found.shows)} show file(s) to {config.user_shows_dir()}?"
        ):
            return
        for s in found.shows:
            try:
                path = suggesting.write(s)
            except FileExistsError:
                console.print(f"[yellow]{escape(str(s.path))} already exists: skipped[/yellow]")
                continue
            console.print(f"[green]Wrote[/green] {escape(str(path))}")
        console.print(
            "Preview one with [cyan]plexlists <show> show top --plex[/cyan], then build "
            "with [cyan]plexlists build-all[/cyan]."
        )

    @app.command(rich_help_panel="General")
    def tui() -> None:
        """Open the interactive app (same as running [cyan]plexlists[/cyan] with no command)."""
        from plexlists.tui import run

        run()

    @app.command("shows", rich_help_panel="General")
    def shows_cmd() -> None:
        """List available shows and where each one is defined."""
        t = Table(title="Shows")
        t.add_column("Show", style="bold cyan")
        t.add_column("Title in Plex")
        t.add_column("Playlists", justify="right")
        t.add_column("Source", style="dim")
        builtin = Path(__file__).parent
        for slug, s in shows.items():
            src = "built-in" if s.source and builtin in s.source.parents else str(s.source)
            t.add_row(slug, escape(s.title), str(len(s.playlists)), escape(src))
        console.print(t)
        console.print(
            f'[dim]Add your own: plexlists new <name> --title "…"  '
            f"(saved in {escape(str(config.user_shows_dir()))})[/dim]"
        )

    @app.command(rich_help_panel="General")
    def new(
        slug: Annotated[
            str,
            typer.Argument(
                help="Short name for the command line, e.g. [cyan]ds9[/cyan].", show_default=False
            ),
        ],
        title: Annotated[
            str,
            typer.Option(
                "--title", "-t", help="The show's title as it appears in Plex.", show_default=False
            ),
        ],
        copy: Annotated[
            str | None,
            typer.Option(
                help="Start from an existing show's file instead of the template "
                "(e.g. to customize a built-in show).",
                show_default=False,
            ),
        ] = None,
    ) -> None:
        """
        Create a show file to fill in with playlists.

        Writes [bold]<config dir>/shows/<slug>.toml[/bold] from a commented template,
        or from an existing show with --copy. A user file with the same name as a
        built-in show replaces it.
        """
        from plexlists.models import KEY_RE

        if not KEY_RE.match(slug):
            raise fail("Name must be lowercase letters, digits, - or _.")
        dest = config.user_shows_dir() / f"{slug}.toml"
        if dest.exists():
            raise fail(f"{dest} already exists.")
        if copy:
            if copy not in shows or shows[copy].source is None:
                raise fail(f"Unknown show '{copy}'. See `plexlists shows`.")
            src_path = shows[copy].source
            assert src_path is not None
            text = src_path.read_text(encoding="utf-8")
        else:
            text = TEMPLATE.replace("{title}", title.replace('"', '\\"'))
        config.ensure_private_dir(dest.parent)
        dest.write_text(text, encoding="utf-8")
        console.print(f"[green]Created[/green] {escape(str(dest))}")
        console.print(f"Edit it, then try [cyan]plexlists {slug} list[/cyan].")

    @app.command(rich_help_panel="General")
    def paths() -> None:
        """Show where plexlists keeps its config, show files and posters."""
        t = Table(show_header=False, box=None)
        t.add_column(style="bold")
        t.add_column()
        t.add_row("Config dir", str(config.app_dir()))
        t.add_row("Your shows", str(config.user_shows_dir()))
        t.add_row("Posters", str(config.app_dir() / "posters") + "/<show>/")
        t.add_row("Built-in shows", str(Path(__file__).parent / "shows"))
        console.print(t)

    # ---------------------------------------------------------------- auth commands

    @app.command(rich_help_panel="Account")
    def login(
        server: Annotated[
            str | None,
            typer.Option(
                "--server",
                "-s",
                help="Name of the Plex server to use. You'll be asked if there's more than one.",
                show_default=False,
            ),
        ] = None,
        store: Annotated[
            config.Store,
            typer.Option(
                help="Where to keep the device key and token. [bold]keyring[/bold]: macOS Keychain "
                "or Linux Secret Service. [bold]file[/bold]: a 0600 file in the config "
                "directory, for headless Linux machines."
            ),
        ] = config.Store.keyring,
        browser: Annotated[
            bool,
            typer.Option(
                "--browser/--no-browser",
                help="Open the approval page in your browser. Use --no-browser on a headless "
                "machine and open the printed link on any device.",
            ),
        ] = True,
        timeout: Annotated[
            int, typer.Option(help="Seconds to wait for you to approve the device.", min=30)
        ] = 300,
    ) -> None:
        """
        Authorize this machine with your Plex account (one time).

        Generates a device key locally, then you approve the device on plex.tv.
        The key and a 7-day token are stored in your OS keychain, and the token
        renews automatically. This device appears as [bold]plexlists (<hostname>)[/bold]
        under Plex Account → Authorized Devices, where you can revoke it anytime.

        Running login again replaces (and revokes) the previous device.
        """
        if store == config.Store.keyring and not config.keyring_backend()[0]:
            raise fail(
                "No OS keychain is available on this machine.\n"
                "  Linux desktop: make sure GNOME Keyring or KWallet is running and unlocked.\n"
                "  Headless Linux: use [cyan]plexlists login --store file[/cyan]."
            )
        try:
            pending = auth.begin_login(timeout)
            console.print("\nApprove [bold]plexlists[/bold] in your Plex account:\n")
            console.print(f"  [link={pending.url}]{pending.url}[/link]\n", soft_wrap=True)
            if browser:
                typer.launch(pending.url)
            with console.status(f"Waiting for approval (up to {timeout // 60} min)..."):
                account, servers = auth.wait_for_approval(pending)
            res = pick_server(servers, server)
        except auth.AuthError as exc:
            raise fail(exc) from None

        auth.complete_login(pending, account, res, store.value)
        console.print(
            f"[green]Logged in as [bold]{escape(account.username)}[/bold] "
            f"using server [bold]{escape(res.name)}[/bold].[/green]"
        )
        with console.status("Checking HTTPS connection..."):
            try:
                plex = auth.check_connection(pending, account, res)
                console.print(f"[green]Connected securely:[/green] {plex._baseurl}")
            except auth.AuthError as exc:
                console.print(f"[yellow]Logged in, but: {exc}[/yellow]")
        where = (
            config.keyring_backend()[1]
            if store == config.Store.keyring
            else str(config.secrets_file())
        )
        console.print(f"[dim]Secrets stored in: {escape(where)}[/dim]")

    @app.command(rich_help_panel="Account")
    def logout(
        keep_device: Annotated[
            bool,
            typer.Option(
                "--keep-device",
                help="Only delete local secrets; don't revoke the device at plex.tv.",
            ),
        ] = False,
    ) -> None:
        """
        Delete stored credentials and revoke this device at plex.tv.

        Removes the device key and token from the keychain (or secrets file),
        deletes the config, and removes this device from your Plex Authorized
        Devices so nothing issued to it keeps working.
        """
        with console.status("Signing out..."):
            msg = auth.logout(keep_device)
        console.print(msg)

    @app.command(rich_help_panel="Account")
    def status(
        check: Annotated[
            bool,
            typer.Option(
                "--check",
                "-c",
                help="Also renew the token if needed and test the HTTPS connection.",
            ),
        ] = False,
    ) -> None:
        """
        Show login state: account, server, where secrets are stored, token expiry.

        Makes no network requests unless [cyan]--check[/cyan] is given.
        """
        cfg = config.load_config()
        t = Table(show_header=False, box=None)
        t.add_column(style="bold")
        t.add_column()
        t.add_row("Config", str(config.config_file()))
        if not cfg.get("client_id"):
            t.add_row("Logged in", "[yellow]no[/yellow] — run [cyan]plexlists login[/cyan]")
            console.print(t)
            return
        store = cfg.get("store", config.Store.keyring)
        secrets = config.load_secrets(store)
        t.add_row(
            "Logged in",
            f"[green]yes[/green] as {escape(str(cfg.get('username')))}"
            if secrets
            else "[red]secrets missing[/red] — run [cyan]login[/cyan]",
        )
        t.add_row("Server", escape(str(cfg.get("server_name", "?"))))
        t.add_row(
            "Device", f"{auth.DEVICE_NAME} ({socket.gethostname()})  [dim]{cfg['client_id']}[/dim]"
        )
        t.add_row(
            "Secrets in",
            config.keyring_backend()[1]
            if store == config.Store.keyring
            else f"{config.secrets_file()} (0600)",
        )
        if secrets and secrets.get("jwt"):
            exp = auth.jwt_expiry(secrets["jwt"])
            if exp:
                left = exp - datetime.now(UTC)
                when = f"{exp:%Y-%m-%d %H:%M} UTC"
                t.add_row(
                    "Token expires",
                    f"{when} ({left.days}d)"
                    if left.total_seconds() > 0
                    else f"{when} [dim](expired; renews automatically on next use)[/dim]",
                )
        for var in (
            "PLEX_URL",
            "PLEX_TOKEN",
            "PLEXAPI_AUTH_SERVER_BASEURL",
            "PLEXAPI_AUTH_SERVER_TOKEN",
        ):
            if os.environ.get(var):
                t.add_row("Override", f"[yellow]{var} is set[/yellow]")
        console.print(t)
        if check and secrets:
            with console.status("Checking..."):
                plex = connect_plex(os.environ.get("PLEX_URL"), None)
            console.print(f"[green]OK:[/green] {escape(plex.friendlyName)} at {plex._baseurl}")

    return app


def pick_server(servers: list[Any], wanted: str | None) -> Any:
    if not servers:
        raise auth.AuthError("No Plex Media Servers found on this account.")
    if wanted:
        match = [s for s in servers if s.name.lower() == wanted.lower()]
        if not match:
            names = ", ".join(s.name for s in servers)
            raise auth.AuthError(f"No server named '{wanted}'. Available: {names}")
        return match[0]
    if len(servers) == 1:
        return servers[0]
    for i, s in enumerate(servers, 1):
        shared = "" if s.owned else " [dim](shared with you)[/dim]"
        console.print(f"  [bold]{i}[/bold]. {escape(s.name)}{shared}")
    while True:
        n = typer.prompt("Which server?", type=int)
        if 1 <= n <= len(servers):
            return servers[n - 1]
        console.print(f"Enter a number from 1 to {len(servers)}.")


TEMPLATE = """# plexlists show file. The file name is the show's name on the command line.
# Episodes are matched by title, so season numbers only break ties.
# Docs: run `plexlists --help`, or look at the built-in shows (`plexlists paths`).

[show]
title = "{title}"            # exactly as it appears in your Plex TV library
label = "{title}"            # short name for tables and generated posters
prefix = "{title}: "         # playlist names in Plex start with this
episode_minutes = 44
# long_episodes = ["Pilot"]  # double-length episodes stored as one file
colors = { top = "#1b1f2a", bottom = "#05070b", accent = "#d4a017", text = "#f2f2f2" }

# Films from your movie library can be part of playlists:
# [films.the_movie]
# name = "The Movie"
# search = "Movie"           # distinctive word to search for
# year = 1999
# minutes = 120

[[playlists]]
key = "favorites"            # used on the command line
name = "Favorites"           # shown in Plex after the prefix
description = "My favorite episodes"
# poster_from = "Pilot"      # artwork for the generated poster: episode, film key or "show"
episodes = [
    [1, "Pilot", "an optional note"],     # [season, "title", "note"?]
    # [2, "Some Two-Parter (1)"],         # parts: "(1)", "Part II", "Part One" all work
    # { film = "the_movie" },
]
"""


def main() -> None:
    make_app()()
