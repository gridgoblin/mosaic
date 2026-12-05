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
- **[mosaic-stash](../mosaic-stash)**, a separate repository: find Stash scenes by performers and tags, and play them (sending markers to Stash comes later).

**Writing a plugin:** see **[PLUGINS.md](PLUGINS.md)**: a complete example, the rules plugins follow, the plugin API, and how to test a plugin.

## Use

```sh
.venv/bin/mosaic video.mkv
.venv/bin/mosaic a.mkv b.mp4 ~/Videos/Series   # files and folders, in that order
.venv/bin/mosaic                               # an empty playlist, to fill from the window
.venv/bin/mosaic --grid 3x5 video.mkv          # 15 parts: 3 rows of 5
```

Each tile shows its time in the video at its top right.

A folder adds the videos directly inside it, not those in its subfolders, sorted by name ("Episode 2" before "Episode 10"). Files that aren't videos are skipped.

With several videos (or a folder), the first one opens paused, so you can look through the playlist first; a single video plays at once. The same goes for videos added to an empty window.

When the parts of a video end, the next video in the playlist starts, and after the last one, the first; a single video loops.

### Deleting files

Delete takes the videos selected in the playlist out of it, and nothing else. **Ctrl+Delete** moves them to a **Deleted** list under it instead, which shows how many wait there; nothing happens to their files yet, and a video playing goes on playing. To change your mind, select videos in the Deleted list and press Delete or **Restore**: they go back to their place in the playlist. The red **Delete** button asks first, listing the files and their total size (No is the default), then moves them to the system trash, where they can be recovered. A file that can't be moved stays in the list, and a message says which. If the video playing was deleted, the next one starts. The Deleted list isn't remembered between sessions: after quitting, its files are still there, untouched.

### Grid

Rows × columns, with as many parts as cells, up to 25. Choose it with `--grid 3x5` (or `-g 3x5`), the grid button at the bottom of the window, or the keys 3, 4 and 5 for a 3×3, 4×4 or 5×5 grid. The button opens a 6×6 picker: hovering a cell lights it and every cell above and to its left, the grid it gives; a click takes it (the arrows and Enter work too). Cells past 25 tiles are greyed out. Wider grids, such as 3×8, come from `--grid`. Changing the grid keeps the same point in the parts (halfway stays halfway), and the last grid used is remembered.

On a wide screen, more columns than rows keep the tiles closer to the video's shape. On an ultrawide 21:9 screen with 16:9 videos, 3×4 and 4×6 fill the tiles best, and 3×5 nearly as well, where 4×4 leaves wide black bands on each side of every tile.

Each tile decodes on the graphics card, which takes a few hundred MB of video memory per tile: 25 tiles need several GB. A tile also takes about 0.2 s to start the first time it is shown, so going to 25 tiles the first time takes a few seconds ("Starting the tiles…").

#### Grids too large for the machine

A tile's memory grows with the video's frame size: a 4K tile takes about 920 MB, a 1080p one about 340 MB. When a grid needs more video memory than is free, the tiles that can't get any decode on the processor instead, with their frames in RAM, which then fills within a minute until the whole system freezes. So mosaic checks first:

- **Before a video opens, and before the grid grows**, it estimates the video memory and RAM the tiles will need, from the video's frame size, and compares them with what is free (video memory as reported by the NVIDIA or AMD driver; on other graphics, RAM only). If they don't fit, it asks: **Use** the largest grid that fits (shaped like yours), **Keep** yours anyway, or **Cancel**.
- **When the grid fits only decoded small**, with an NVIDIA card, the tiles decode the video straight to their own size: the card shrinks each frame as it decodes, and a 4K tile then takes about 460 MB instead of 920, so twice as many fit. Seeking is about twice as slow that way, and small videos would take more, so it is only done when the grid wouldn't fit otherwise. An enlarged tile is decoded again at the screen's size, and back at its own when it shrinks.
- **The graphics card decodes only so many frames a second**: about 200 of 4K H.264 on an RTX 2080, twice as many of HEVC, so about 6 tiles of a 4K H.264 video at 30 fps. Past that the tiles drop frames, whatever the memory. mosaic learns this speed for each codec from the tiles playing (when they can't keep up, and when they play smoothly faster than it knew), then asks before a grid too large for it plays, offering the largest grid it decodes in time. Speeds are learned for each graphics card, and still after **Keep**, so a speed learned while the machine was busy rises once a larger grid plays smoothly.
- **With the processor's own graphics beside an NVIDIA card** (an Intel UHD 630 next to an RTX 2080, say), the tiles the NVIDIA card can't decode in time go to it, as many as it decodes in time and the idle cores carry. Its frames are copied through RAM, about 0.8 of a core for a 4K tile at 30 fps: 4K H.264 at 3×4 then shows 94–98% of its frames instead of 31%, for about 5 cores. With the cores busy, it gets fewer tiles, or none. A codec it can't decode (AV1 on a UHD 630) is remembered, and its tiles go back to the card. mosaic finds it by its VA-API driver (Intel's iHD on Fedora is RPM Fusion's `intel-media-driver`: Fedora's own leaves out H.264 and HEVC).
- **A codec the graphics card can't decode** (AV1 on an RTX 2080, say) has all its tiles decoding on the processor, every frame in RAM. mosaic notices, remembers it for that card, and from then on estimates that codec's grids with the processor's costs. If the tiles already playing don't fit the RAM, it stops them and asks.
- **While a video plays**, it watches every second. If the RAM runs out while mosaic grows, or some tiles fall back to the processor, it stops the tiles at once, before the system freezes, and asks the same question. If the tiles drop many of their frames (they can't keep up), it pauses the grid and asks, offering as many tiles as the card still decoded in time.

**Keep** is remembered for that frame size and number of parts: mosaic doesn't ask again, and doesn't watch that video.

### Mouse

| Where | Action |
| --- | --- |
| A tile | Enlarges it over the grid (it grows from its place in half a second) and plays its sound. The other tiles pause to save power, but the grid's time goes on: the lower time bars keep moving while the enlarged tile plays. At the end of its part, the next part is enlarged from its start (after the last part, the first) |
| The enlarged tile | Back to the grid: the tile shrinks to its place in half a second (the place of the part shown last, if you moved to another part), and the tiles go on from the grid's time |
| Lower time bars | Seek every tile at once. The first is the whole video, split into one segment per part, each with its handle (a click or drag in any segment sets the same point in every part); the second is one part |
| Upper time bar (shown with an enlarged tile, its part and times above it) | Seeks the enlarged tile within its part; while paused, hovering it shows the frame at that point and its time to a tenth of a second |
| **Part *n* ▶** at the right of the enlarged tile, in the last seconds of its part | Enlarges the next part instead, from its start |
| **◀ Part *n*** at the left, in the first seconds of the part | Enlarges the previous part instead, from its start |
| Wheel over the video | Volume |
| Playlist: double-click | Plays that video |
| Playlist: drag | Reorders the videos |
| **Remove**, under the playlist | Removes the selected videos from the playlist; their files stay |
| **Restore**, in the Deleted list | Puts the selected videos back in the playlist, where they were |
| The red **Delete**, in the Deleted list | Moves every file of the list to the trash, after asking |
| Files or folders dropped on the window | Adds them to the playlist |
| A panel's title (playlist, plugins' panels): drag | Moves the panel to the left or right side, or onto another panel to share its place as tabs. The layout is kept for next time |

### Keys

| Key | Action |
| --- | --- |
| Space, or the media play key | Play / pause (only the enlarged tile, while one is enlarged) |
| ← / → | Back / forward 5 seconds (only the enlarged tile, while one is enlarged). At the start of an enlarged part, ← goes on near the end of the previous part; at its end, → goes on in the next |
| Shift+← / Shift+→ | Back / forward half a second, the same way |
| ↑ / ↓ | Volume up / down |
| M | Mute |
| Esc | Back to the grid, or out of full screen |
| F or F11 | Full screen |
| N / P, or the media next and previous keys | Next / previous video (paused if the video was paused) |
| 3 / 4 / 5 | 3×3, 4×4 or 5×5 grid |
| L | Show or hide the playlist |
| Ctrl+O | Add videos |
| Ctrl+, | Configuration |
| Alt+F, Alt+V, Alt+P | The File, View and Playback menus (hidden in full screen) |
| Delete | Takes the videos selected in the playlist out of it (the files stay); in the Deleted list, puts them back (plugins use it for their own lists: the list clicked last wins) |
| Ctrl+Delete | Moves the videos selected in the playlist to the Deleted list, whose red **Delete** button moves their files to the trash |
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
| `media.py` | Video files, times, frame sizes, oshash |
| `resources.py` | What a grid costs in video memory and RAM, what is free, the largest grid that fits |
| `guard.py` | Asks for a smaller grid before a video or grid too large, and watches memory and speed while playing |
| `config.py` | The .env file and the Configuration dialog |
| `plugins/` | The plugin API (`api.py`), loading (`loader.py`), and installing from the window (`installer.py`) |
| `testing.py` | Test fixtures and helpers, for mosaic's tests and plugins' (a pytest plugin) |
| `tests/` | pytest, with the fixtures of `testing.py` |

## License

MIT: see [LICENSE](LICENSE).
