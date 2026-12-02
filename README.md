# mosaic

Plays parts of a video at the same time, in a grid (4×4 by default), with one time bar for all of them. With *N* parts, part *n* starts at *n* × duration / *N*, so together the tiles cover the whole video. Several videos make a playlist.

![16 parts of a 160 s video playing at once, seeking from the time bar, then switching to a 3×5 grid](docs/mosaic.webp)

Two time bars run across the bottom of the window:

- the **whole video**, split into one segment per part (the segments touch, with a black line between them), each with its own handle: every handle stands at the same point of its part, so the bar shows where each tile is in the whole video;
- below it, **one part**: a single handle, which moves *n* times faster than the handles above.

Clicking or dragging in either bar, or in any segment of the first, seeks every tile.

| The grid, paused | An enlarged tile, hovering its own time bar |
| --- | --- |
| ![A 4×4 grid: each tile shows its part, 10 s apart](docs/grid.webp) | ![One tile enlarged over the grid, with the frame preview above its time bar](docs/zoom.webp) |

The demo video is a generated test pattern (moving gradients with the time written on them).

## Install and run

See **[RUNNING.md](RUNNING.md)**: install, run, plugins (none is installed by default), turning them off, configuration, and tests.

## Plugins

Plugins are Python packages that register under the `mosaic.plugins` entry point group; mosaic starts every one installed in its virtualenv. Install, uninstall or turn them off in File > Configuration > Plugins.

- **[mosaic-tagger](../mosaic-tagger)**, a separate repository: markers with a start, an end and tags.
- **[mosaic-stash](../mosaic-stash)**, a separate repository: markers sent to and loaded from Stash (not written yet).

**Writing a plugin:** see **[PLUGINS.md](PLUGINS.md)**: a complete example, the rules plugins follow, the plugin API, and how to test a plugin.

## Use

```sh
.venv/bin/mosaic video.mkv
.venv/bin/mosaic a.mkv b.mp4 ~/Videos/Series   # files and folders, in that order
.venv/bin/mosaic                               # an empty playlist, to fill from the window
.venv/bin/mosaic --grid 3x5 video.mkv          # 15 parts: 3 rows of 5
```

A folder adds the videos directly inside it, not those in its subfolders, sorted by name ("Episode 2" before "Episode 10"). Files that aren't videos are skipped.

When the parts of a video end, the next video in the playlist starts, and after the last one, the first; a single video loops.

### Grid

Rows × columns, with as many parts as cells, up to 25. Choose it with `--grid 3x5` (or `-g 3x5`), the **Grid** boxes at the bottom of the window, or the keys 3, 4 and 5 for a 3×3, 4×4 or 5×5 grid. The boxes allow only grids of 25 cells or fewer: with 3 rows, up to 8 columns. Changing the grid keeps the same point in the parts (halfway stays halfway), and the last grid used is remembered.

On a wide screen, more columns than rows keep the tiles closer to the video's shape. On an ultrawide 21:9 screen with 16:9 videos, 3×4 and 4×6 fill the tiles best, and 3×5 nearly as well, where 4×4 leaves wide black bands on each side of every tile.

Each tile decodes on the graphics card, which takes a few hundred MB of video memory per tile: 25 tiles need several GB. A tile also takes about 0.2 s to start the first time it is shown, so going to 25 tiles the first time takes a few seconds ("Starting the tiles…").

### Mouse

| Where | Action |
| --- | --- |
| A tile | Enlarges it over the grid and plays its sound; the other tiles pause. At the end of its part, the next part is enlarged from its start (after the last part, the first) |
| The enlarged tile | Back to the grid, which goes on from where it was paused |
| Lower time bars | Seek every tile at once. The first is the whole video, split into one segment per part, each with its handle (a click or drag in any segment sets the same point in every part); the second is one part |
| Upper time bar (shown with an enlarged tile, its part and times above it) | Seeks the enlarged tile within its part; while paused, hovering it shows the frame at that point and its time to a tenth of a second |
| **Part *n* ▶** at the right of the enlarged tile, in the last seconds of its part | Enlarges the next part instead, from its start |
| **◀ Part *n*** at the left, in the first seconds of the part | Enlarges the previous part instead, from its start |
| Wheel over the video | Volume |
| Playlist: double-click | Plays that video |
| Playlist: drag | Reorders the videos |
| Files or folders dropped on the window | Adds them to the playlist |

### Keys

| Key | Action |
| --- | --- |
| Space, or the media play key | Play / pause (only the enlarged tile, while one is enlarged) |
| ← / → | Back / forward 5 seconds (only the enlarged tile, while one is enlarged) |
| Shift+← / Shift+→ | Back / forward half a second, the same way |
| ↑ / ↓ | Volume up / down |
| M | Mute |
| Esc | Back to the grid, or out of full screen |
| F or F11 | Full screen |
| N / P, or the media next and previous keys | Next / previous video |
| 3 / 4 / 5 | 3×3, 4×4 or 5×5 grid |
| L | Show or hide the playlist |
| Ctrl+O | Add videos |
| Ctrl+, | Configuration |
| Alt+F, Alt+V, Alt+P | The File, View and Playback menus (hidden in full screen) |
| Delete | Remove the videos selected in the playlist (plugins use it for their own lists: the list clicked last wins) |
| Q | Quit |

Only the enlarged tile is heard: in the grid, all tiles are muted. The volume and the last folder opened are remembered between sessions.

The tiles decode on the GPU when mpv can (nvdec, else VA-API, else the CPU); a slow tile is sped up or slowed down slightly, or seeked, to stay in sync with the first one.

## Tests

See [RUNNING.md](RUNNING.md#tests).

## Code

| Module | What it holds |
| --- | --- |
| `app.py` | `main()`: arguments, .env, file limit, fast quit |
| `player.py` | The window: playlist, grid, zoom, keys, sync, menus, places for plugins |
| `tiles.py` | The grid of tiles, each drawing one libmpv player |
| `widgets.py` | Time bar, frame preview, buttons |
| `thumbnails.py` | Frames extracted with ffmpeg |
| `media.py` | Video files, times, oshash |
| `config.py` | The .env file and the Configuration dialog |
| `plugins/` | The plugin API (`api.py`), loading (`loader.py`), and installing from the window (`installer.py`) |
| `testing.py` | Test fixtures and helpers, for mosaic's tests and plugins' (a pytest plugin) |
| `tests/` | pytest, with the fixtures of `testing.py` |

## License

MIT: see [LICENSE](LICENSE).
