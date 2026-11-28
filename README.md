# plexlists

Build curated TV show playlists in Plex, matched by episode title.

- **Title matching:** works whether your rips use DVD or aired order. Two-parters
  match as separate parts ("Descent (1)", "Part II") or one combined file.
  Built-in episodes also carry their IMDb IDs, so when Plex knows an episode's ID
  it matches even if Plex titles it differently.
- **In-place updates:** rebuilding adds, removes and reorders items without
  recreating the playlist, so custom posters survive. Rename a playlist (or change
  the show's `prefix`) and the next build renames it in Plex instead of making a new one.
- **Posters:** generate title cards over artwork from your Plex library, or
  import your own image and have it cropped to fit.
- **Shows as TOML:** ships with *The X-Files*, five *Star Trek* series (the
  original, *The Next Generation*, *Deep Space Nine*, *Voyager*, *Enterprise*),
  *Babylon 5*, *Defiance*, *Stargate SG-1* and *Stargate Atlantis*; add your
  own without writing Python.
- **Holiday movies:** a built-in set of collections for Christmas, Thanksgiving,
  Halloween, New Year's, Valentine's Day, Easter and the Fourth of July, with
  every film matched by its IMDb ID.
- **Top-rated on IMDb:** every built-in show has a "Top 20 on IMDb" playlist,
  chosen from IMDb's episode ratings and kept up to date as they change.
- **Suggestions for your library:** `plexlists suggest` (or `s` in the app) writes
  a show file for every TV show in your Plex libraries, with its top-rated
  episodes and each season's best, plus playlists of your best-rated films.
- **Interactive app:** run `plexlists` with no command for a Textual TUI to browse,
  check, build and manage posters. Every action is also a CLI command for scripting.
- **Secure login:** Plex's JWT device flow, with the key in your OS keychain
  and HTTPS-only connections.

## Install

```sh
uv tool install --editable --force ~/Development/plexlists
plexlists --help
```

`--editable` runs the code in your project folder, so changes take effect the
next time you run `plexlists`; reinstall only when dependencies change. `--force`
replaces an earlier install. To install a fixed copy from GitHub instead:
`uv tool install git+https://…`

From the project folder without installing: `uv run plexlists …`

## Interactive app

```sh
plexlists
```

Shows are listed on the left, collapsed; open one to see its playlists (`z`
opens or closes them all). Select a show to act on all of its playlists, or
select a single playlist.

With a saved login the app connects to Plex in the background as it opens and
checks every playlist, so the match marks and episode details fill in by
themselves; shows your server doesn't have are dimmed. The header shows how far
that check has got, and the connection state: 🟢 connected, 🟡 connecting, 🔴 the last attempt failed,
⚪ not connected (or not logged in).

Each playlist shows when it was created and last updated in Plex. Plex keeps
those times itself, per server; plexlists reads them whenever it connects and
remembers the last answer, so they're shown as soon as the app opens.

Opening a playlist lists each entry's episode number, air date, length and
whether you've watched it, with Plex's summary of the highlighted episode
underneath, and marks the next one to watch. The tree and the show view give
each playlist's progress ("12/27"). This loads by itself once connected; without a saved login, press
`c` to connect.

| Key | Action |
|---|---|
| `c` | Check: match episodes against your library without changing Plex |
| `b` | Build: create or update playlists, and upload changed posters |
| `p` | Generate title-card posters from Plex artwork (asks before replacing existing ones) |
| `v` | View the selected playlist's poster in your image viewer |
| `o` | Open the posters folder in Finder |
| `e` | Edit the show file in `$EDITOR` (copies a built-in show to your folder first) |
| `x` | Delete playlists from Plex (asks first) |
| `r` | Reload show files and re-read your Plex library |
| `i` | Download or update IMDb's ratings, for the playlists built from them (asks first; shows progress, and Cancel stops it) |
| `s` | Suggest show files for what's in your Plex libraries, from IMDb's ratings: tick the ones to add |
| `z` | Collapse all shows in the list, or expand them again |
| `/` | Filter the list by show, playlist or episode title (`esc` clears it) |
| `a` | Account: log in or out |
| `g` | Hide or show the log |
| `q` | Quit |

## Command line

```sh
plexlists login                       # once: approve this device on plex.tv
plexlists shows                       # available shows
plexlists tng list                    # playlists for a show
plexlists tng show borg               # episodes in a playlist
plexlists tng show borg --plex        # …with episode numbers, air dates, watched
plexlists tng list --plex             # …with matches, created dates, progress
plexlists tng build --all --dry-run   # check matches and what would change
plexlists tng posters --all           # optional: generate title-card posters
plexlists tng poster borg ~/borg.png  # or use your own image (file or URL)
plexlists tng build --all             # create / update playlists in Plex
plexlists tng build --all --user kid   # for a managed or shared user, not you
plexlists tng build --all --collection # as collections, which every user sees
plexlists tng remove borg             # delete a playlist from Plex
plexlists tng prune                   # delete ones you took out of the show file
plexlists suggest --dry-run           # show files for the rest of your library
plexlists status                      # login state and token expiry
```

Tab completion: `plexlists --install-completion`.

### On a schedule

`plexlists build-all` builds every playlist of every show your server has, and
skips the shows it doesn't. Run it from cron or launchd so playlists fill in as
you add seasons:

```cron
# every night at 03:30; --quiet prints only what changed or went wrong
30 3 * * * /Users/you/.local/bin/plexlists build-all --quiet
# weekly IMDb ratings for the "Top on IMDb" playlists (skips if under 7 days old)
15 3 * * * /Users/you/.local/bin/plexlists imdb update --max-age 7 > /dev/null
```

It exits with status 1 if a playlist couldn't be built. The saved login renews
its token when the command runs. Add `--prune` to also delete playlists you've
taken out of a show file.

plexlists remembers the Plex ID of every playlist and collection it builds, so
`prune` only ever deletes those: playlists you made yourself are never touched.

## Top-rated episodes from IMDb

A playlist can be built from IMDb's ratings instead of a list. Each built-in show
has one, `top`: its 20 highest-rated episodes, in the order they aired. It needs
IMDb's data on your computer first:

```sh
plexlists imdb update          # ~300 MB download, under a minute to build
plexlists tng show top         # the episodes, with their IMDb ratings
plexlists tng build top
```

`imdb update` downloads IMDb's public datasets (from datasets.imdbws.com, for
personal, non-commercial use) and keeps the rated titles in
`<config dir>/imdb.sqlite`. Run it again now and then (it skips the download
while the data is under a week old) and the playlists follow the new ratings on
the next build. Until then they're skipped, and `build-all` says so once.

In the app, press `i` to download or update the data. Until you do, these
playlists are marked "needs IMDb data"; afterwards each one's header says what
its rule is and how old the data is.

Write your own with a `rule` in place of `episodes`:

```toml
[show]
title = "Star Trek: The Next Generation"
imdb = "tt0092455"             # which series on IMDb; without it, matched by title

[[playlists]]
key = "best-early"
name = "The Best of Seasons 1–3"
rule = { top = 10, seasons = [1, 3], min_votes = 1000, order = "rating" }
```

| Key | Meaning |
|---|---|
| `top` | How many episodes. Left out: every one that qualifies. |
| `min_rating` | Only episodes rated at least this, out of 10. |
| `min_votes` | Only episodes with at least this many votes. |
| `seasons` | `[first, last]`: only these seasons. |
| `per_season` | Only the best this many of each season: `1` for each season's best. |
| `owned` | `true`: choose from the episodes in your library, so `top` and `per_season` count only episodes you have. Left out, a missing episode is listed as missing. |
| `order` | `"aired"` (default) or `"rating"`, best first. |

The episodes are matched to your library by IMDb ID or title, like any others.

### Films by rule

In a movies file, a rule picks from every film on IMDb, and the playlist holds
the ones in your library, matched by IMDb ID:

```toml
[show]
title = "IMDb Picks"
movies = true
prefix = ""

[[playlists]]
key = "80s-horror"
name = "80s Horror"
rule = { genres = ["Horror"], years = [1980, 1989], min_rating = 7 }

[[playlists]]
key = "best"
name = "The Best of the Collection"
rule = { top = 50, min_votes = 25000, order = "rating" }
```

| Key | Meaning |
|---|---|
| `genres` | IMDb genres a film must have, all of them: `["Horror", "Comedy"]`. |
| `exclude_genres` | Genres it mustn't have. |
| `years` | `[first, last]` release years. |
| `min_rating`, `min_votes` | As for episodes. `min_votes` is 1000 unless you set it, to keep obscure titles out. |
| `types` | IMDb title types: `["movie"]` by default; also `"tvMovie"`, `"tvSpecial"`, `"video"`. |
| `top` | Only the best-rated this many *of the ones you have*. |
| `order` | `"year"` (default) or `"rating"`, best first. |

Save it as `<config dir>/shows/picks.toml` and it's a show like any other:
`plexlists picks build --all --collection`. Films you don't have aren't listed as
missing; the playlist grows as you add them to Plex.

## Suggestions for your library

The built-in shows are a handful; your library has more. `suggest` reads your
Plex libraries and, from IMDb's data, writes a show file for each TV show that
doesn't have one yet:

```sh
plexlists suggest --dry-run    # what it would write
plexlists suggest              # write them (asks first)
plexlists build-all            # build them, with everything else
```

Each show is matched to IMDb by the ID Plex has for it (or its title), and gets:

- **Top 20 on IMDb** (top 10 for a show with fewer than 60 rated episodes)
- **Best of Each Season**, for a show with three seasons or more

Both use `owned = true`, so they're chosen from the episodes you have: if your
library holds only some seasons, the top 20 are the best 20 of those. A show
with fewer than 10 rated episodes on IMDb, or that IMDb doesn't know, is
skipped and listed with the reason.

Your films get one movies file, `imdb-picks`: your 50 best-rated films, and the
best 25 of each decade and genre where you have at least 10 films.

Nothing changes in Plex until you build. The files are ordinary show files in
`<config dir>/shows/`: edit them, or delete the ones you don't want. Running
`suggest` again only suggests shows that still have no file, so it never
replaces one. In the app, press `s`, untick what you don't want (`a` unticks
everything), and choose **Add selected**: the new shows appear in the list, ready
to preview and build.

## Holiday movies

`holidays` is a movies file: no TV show, only films, one list per holiday.
164 films in all, each set on or around its holiday, with its IMDb ID, year and
runtime taken from IMDb's title data. Build them as collections in your movie
library, so everyone on the server sees them:

```sh
plexlists holidays list                                  # the holidays
plexlists holidays show christmas                        # the films, by year
plexlists holidays build --all --collection --dry-run    # which ones you have
plexlists holidays build --all --collection
```

Films are matched by IMDb ID, so a different title or year in Plex doesn't
matter; a film without one in Plex is looked up by title and year. Films you
don't have are skipped. A collection goes in the movie library that holds most
of its films. Built as playlists (no `--collection`), they work like any other,
and `build-all` builds them that way.

To change the lists, `plexlists new holidays --title "Holiday Movies" --copy holidays`
and edit the copy. A movies file sets `movies = true` and lists `films` instead of
`episodes`:

```toml
[show]
title = "Holiday Movies"
movies = true
prefix = ""

[[playlists]]
key = "christmas"
name = "Christmas Movies"
poster_from = "Elf"
films = [
    { name = "Elf", year = 2003, imdb = "tt0319343", minutes = 97 },
    { name = "Die Hard", year = 1988, imdb = "tt0095016", note = "Yes, it's a Christmas movie" },
]
```

## Posters

Put images in `<config dir>/posters/<show>/`, named by playlist key:

| File | Used as |
|---|---|
| `borg.jpg` | Poster. Square, around 1000×1000. |
| `borg-art.jpg` | Background art. 16:9. |

`png` and `webp` also work. `build` uploads an image when it's new or changed.
`plexlists paths` shows where `<config dir>` is (on macOS,
`~/Library/Application Support/plexlists`).

You don't have to place the files by hand:

```sh
plexlists tng posters --all                  # title cards over artwork from Plex
plexlists tng posters --all --plain          # text on a gradient, no Plex needed
plexlists tng poster borg ~/Downloads/x.png  # your own image, cropped to a square
plexlists tng poster borg https://…/x.jpg --art   # …or to 16:9 background art
plexlists tng pull-posters --all             # save artwork you chose in Plex itself
```

`posters` also saves the same artwork, without the text, as the playlist's
background art if it doesn't have any (`--no-art` turns that off).

`posters` skips playlists that already have an image, and `poster` refuses to
replace one, unless you pass `--force`.

A generated poster uses the still of the playlist's first episode. To choose,
set `poster_from` on the playlist in the show file:

```toml
[[playlists]]
key = "borg"
poster_from = "Q Who"          # an episode title: its still
# poster_from = "first_contact"  # a key from [films]: the film's art
# poster_from = "show"           # the show's background
```

If Plex can't be reached or has no artwork, the poster falls back to the plain
gradient.

## Adding a show

```sh
plexlists new farscape --title "Farscape"                # from a template
plexlists new tng --title x --copy tng                   # customize a built-in show
```

This writes `<config dir>/shows/<name>.toml`. A file there with the same name as a
built-in show replaces it. The format is documented at the top of
`src/plexlists/models.py`, and `src/plexlists/shows/` has full examples.

An episode can carry its IMDb ID after the title (and note), which settles the
match whenever Plex knows the episode's ID: `[3, "Sarek", { imdb = "tt0708769" }]`.

## Environment variables

| Variable | Purpose |
|---|---|
| `PLEX_URL`, `PLEX_TOKEN` | Server URL / legacy token instead of `login` (not recommended) |
| `PLEXLISTS_<SHOW>_TITLE` | Show title in your Plex library, e.g. `PLEXLISTS_TNG_TITLE` |
| `PLEXLISTS_CONFIG_DIR` | Use a different config directory |

## Development

```sh
uv sync                 # create .venv with dev tools
uv run pytest           # tests (offline, against a fake Plex server; includes TUI tests)
uv run textual run --dev plexlists.tui:PlexlistsApp   # TUI with live CSS reload
uv run ruff check .     # lint
uv run ruff format .    # format
uv run ty check         # type check
```

| Module | Contents |
|---|---|
| `models.py` | Show file format and loader |
| `titles.py`, `matching.py` | Title normalization and episode matching |
| `sync.py` | Finding shows and films in Plex, in-place playlist sync, artwork upload |
| `imdb.py` | IMDb dataset download, local database, rule playlists |
| `suggest.py` | Show files suggested for what's in Plex, from IMDb's data |
| `posters.py` | Generated posters |
| `auth.py`, `config.py` | Plex login, keychain storage, config paths |
| `service.py` | Plex operations shared by the CLI and TUI |
| `report.py` | Result formatting |
| `cli.py` | Typer CLI |
| `tui.py` | Textual app |
