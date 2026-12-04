# Writing a mosaic plugin

A plugin is a Python package that adds something to mosaic: a dock, keys, captions on the tiles, a page in the configuration, a connection to another program. The tagger ([mosaic-tagger](../mosaic-tagger)) and mosaic-stash are plugins: each in its own repository.

This guide builds a small but complete one, explains the rules plugins follow, and lists everything the plugin API offers. To install and run plugins, see [RUNNING.md](RUNNING.md).

## How plugins are found and run

- A plugin registers a class under the **`mosaic.plugins` entry point group** in its `pyproject.toml`. mosaic finds every plugin installed in its virtualenv this way, in the order of their names, when it starts.
- mosaic makes one instance of the class and calls its **`setup(context)`** once the window is built, before any video plays. It calls **`shutdown()`** when the window closes.
- The **`PluginContext`** given to `setup()` is the plugin's only way into the player: its state, a few actions, and places in the window to add things. Never use the window's own attributes (`context.window` is only for parenting dialogs and widgets): they change without notice, and the context doesn't.
- Everything runs **in mosaic's process, on the Qt thread**: a plugin that blocks freezes all the tiles.
- A plugin that raises in `setup()`, can't be imported, or was written for another API version is **skipped**, and File > Configuration > Plugins says why. The player still starts.

## A complete example: bookmarks

Press B to bookmark the time of the enlarged tile (or of the tile under the mouse). The bookmarks of the video playing are listed in a dock; double-clicking one goes back there.

### The files

```
mosaic-bookmarks/
├── pyproject.toml
├── README.md
└── src/
    └── mosaic_bookmarks/
        └── __init__.py
```

The distribution is named `mosaic-<something>`, its module `mosaic_<something>`.

### `pyproject.toml`

```toml
[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[project]
name = "mosaic-bookmarks"
version = "0.1.0"
description = "Bookmarks for mosaic"
requires-python = ">=3.11"
dependencies = ["mosaic>=0.1,<1"]

[project.entry-points."mosaic.plugins"]
bookmarks = "mosaic_bookmarks:BookmarksPlugin"
```

The entry point's name (`bookmarks`) is the plugin's name in the configuration, and what turning it off remembers: don't change it later.

Don't list PySide6 in `dependencies`: mosaic brings the exact version it was built with, and another version would break it.

### `src/mosaic_bookmarks/__init__.py`

<!-- The test tests/test_plugin_guide.py runs this example: keep them in step. -->

```python
"""Bookmarks: B marks the time of the enlarged tile (or of the tile under the mouse),
and double-clicking a bookmark goes back there."""

import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDockWidget, QListWidget, QListWidgetItem

from mosaic.plugins import Plugin

MODIFIERS = Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier


class BookmarksPlugin(Plugin):
    name = "Bookmarks"

    def setup(self, context):
        self.context = context
        self.settings = context.settings("bookmarks")
        self.bookmarks = json.loads(self.settings.value("bookmarks", "{}"))  # {video: [seconds]}

        self.list = QListWidget()
        self.list.setFocusPolicy(Qt.NoFocus)  # keys stay with the player
        self.list.itemDoubleClicked.connect(lambda item: context.go_to(item.data(Qt.UserRole)))
        self.dock = QDockWidget("Bookmarks")
        self.dock.setObjectName("bookmarks")
        self.dock.setWidget(self.list)
        context.add_dock(self.dock)

        context.add_key_handler(self.handle_key)
        context.video_changed.connect(self.show_bookmarks)
        self.show_bookmarks(context.current_video() or "")

    def handle_key(self, key, modifiers):
        if key != Qt.Key_B or modifiers & MODIFIERS:
            return False  # not ours: the player and other plugins get it
        video = self.context.current_video()
        tile = self.context.zoomed_tile()
        if tile is None:
            tile = self.context.hovered_tile()
        seconds = self.context.tile_time(tile) if tile is not None else None
        if video is None or seconds is None:
            return True  # ours, but nothing to bookmark
        times = self.bookmarks.setdefault(video, [])
        times.append(round(seconds, 1))
        times.sort()
        self.dock.show()
        self.show_bookmarks(video)
        return True

    def show_bookmarks(self, video):
        self.list.clear()
        for seconds in self.bookmarks.get(video, []):
            minutes, rest = divmod(seconds, 60)
            item = QListWidgetItem(f"{int(minutes):02d}:{rest:04.1f}")
            item.setData(Qt.UserRole, seconds)
            self.list.addItem(item)

    def shutdown(self):
        self.settings.setValue("bookmarks", json.dumps(self.bookmarks))
        self.settings.sync()
```

### Trying it

1. File > Configuration… > Plugins > **Install…**, choose the `mosaic-bookmarks` folder, then **Install**. (Or, from mosaic's folder: `.venv/bin/pip install -e ../mosaic-bookmarks`.)
2. **Restart now**. The plugin is listed as "loaded", and View has a Bookmarks entry.

A folder is installed *editable*: change the code, quit and start mosaic again, and the change is there. Nothing needs installing again, unless `pyproject.toml` changes (a new entry point, a new dependency).

## Rules

**Use only the context.** Everything a plugin needs from the player goes through `PluginContext`. Import from `mosaic.plugins` only, never from mosaic's other modules (`mosaic.media`, `mosaic.player`…): they change without notice. If something is missing, add it to the API (`src/mosaic/plugins/`, and to the reference below) rather than reaching around it.

**Never block the Qt thread.** No network calls, long file reads or `time.sleep` in `setup()`, key handlers, `ticked` or `video_changed`. Use `QNetworkAccessManager` or `QProcess` (both are asynchronous), or a `QThreadPool` worker that hands its result back with a signal. Widgets may only be touched from the Qt thread.

**Keys.** A key handler returns True only for keys it used; anything else goes on to the other plugins and the player. Ignore keys pressed with Ctrl, Alt or Meta (the menus use Alt) unless you mean them. Handlers run before the player's own shortcuts, so taking Space, the arrows, F, M, N, P, L, Q, Esc or the digits breaks the player: see the key table in [README.md](README.md#keys), and the keys of the plugins you use (each one's README lists them).

**Focus.** Give lists, tables, buttons and tabs `setFocusPolicy(Qt.NoFocus)`, and text fields `Qt.ClickFocus`. A widget with the default policy takes the keyboard focus, and then Space or the arrows go to it instead of the player. Keys typed in a text field reach `add_field_key_handler` handlers, not key handlers; Esc and Enter give the keys back to the player. A widget that must keep the focus when clicked (such as a list of suggestions that keeps the field typing) sets the Qt property `keepsTextFocus` to True. A text field with the Qt property `arrowsSeekAtEdges` set to True lets ← and → seek like outside a field once its cursor can't go further: ← with the cursor at the start, → at the end (no selection).

**Delete.** Delete goes to the list clicked last (the player uses it, and Ctrl+Delete, in the playlist and its Deleted list). If your plugin has a list where Delete removes items, check `context.last_clicked_list()` is that list in your key handler.

**Settings and data.** Small settings go in `context.settings("<your name>")`, a `QSettings` group in mosaic's settings file. Larger data goes in a file of your own under `$XDG_DATA_HOME/mosaic/` (`~/.local/share/...`); the tests point `XDG_DATA_HOME` and `XDG_CONFIG_HOME` to a temporary folder, so always build the path from them. Save in `shutdown()` and after important changes: mosaic ends its process at once after closing, and nothing runs later.

**Secrets and URLs** (API keys, a server's address) come from environment variables, which users set in File > Configuration > Environment (kept in a private `.env` file) or in their shell. Read `os.environ` when you use the value, not once in `setup()`: values saved in the dialog apply at once. Name your variables with your plugin's name as a prefix (`BOOKMARKS_URL`, `BOOKMARKS_API_KEY`), and say in your README which ones you read: mosaic itself knows none of them.

**Your own configuration page:** `context.add_settings_page("Bookmarks", factory)`. The factory makes a fresh `QWidget` each time the dialog opens; if it has a `save()` method, it is called when OK is pressed:

```python
class Page(QWidget):
    def __init__(self, parent, settings):
        super().__init__(parent)
        self.settings = settings
        self.limit = QSpinBox(self)
        self.limit.setValue(int(settings.value("limit", 50)))

    def save(self):
        self.settings.setValue("limit", self.limit.value())

context.add_settings_page("Bookmarks", lambda parent: Page(parent, self.settings))
```

**Between plugins.** A plugin offers an object with `context.provide("name", obj)`; another gets it with `context.service("name")` (None if that plugin isn't running). Plugins start in the order of their names, so the one you need may start after yours: ask for the service when you use it, not in `setup()`, and work (or say clearly why not) without it. If your plugin can't work at all without another, add that plugin's package to your `dependencies`, as mosaic-stash depends on mosaic-tagger. Each plugin's README says which services it provides. Dependencies go one way: a plugin may know the plugins it builds on, never the ones that build on it, and mosaic knows none.

**Errors.** An exception in `setup()` skips the plugin. An exception later, in a key handler or a slot, is printed and the player goes on, but your plugin may be left half done: catch what you expect (a server that doesn't answer, a file that can't be read) and tell the user, in a label or a `QMessageBox`.

**API versions.** `Plugin.api_version` is the API your plugin was written for, `API_VERSION` when you subclass. When a change to the API breaks existing plugins, mosaic raises its `API_VERSION`, and plugins written for another version are skipped with a message, rather than crashing. Adding to the API doesn't raise it.

## The plugin API

`from mosaic.plugins import API_VERSION, Plugin, PluginContext`, and the helpers below. The source, with its docstrings, is [`src/mosaic/plugins/api.py`](src/mosaic/plugins/api.py).

### `Plugin`

| | |
| --- | --- |
| `name` | Shown in the configuration (the entry point's name if empty) |
| `api_version` | The API the plugin was written for |
| `setup(context)` | Once the window is built, before any video plays |
| `shutdown()` | When the window closes: save here |

### `PluginContext`

**Signals**

| | |
| --- | --- |
| `video_changed(path)` | Another video plays; `""` when there is none |
| `ticked()` | Ten times a second while a video is loaded, after the tiles moved: update what follows the time here |

**State**

| | |
| --- | --- |
| `current_video()` | The path of the video playing, or None |
| `duration()` | Its length, in seconds |
| `parts()` | How many parts it is cut into (the grid's cells) |
| `part_length()` | The length of one part, in seconds |
| `part_start(n)` | Where part *n* starts, in seconds into the video |
| `tile_count()` | Tiles that exist, including hidden ones beyond the grid (*n* ≥ `parts()`) |
| `tile_time(n)` | Tile *n*'s time, in seconds into the video, or None before it has one |
| `zoomed_tile()` | The enlarged tile, or None |
| `hovered_tile()` | The tile under the mouse, or None |
| `playing()` | Whether it plays |
| `last_clicked_list()` | The list or table clicked last: what Delete acts on |

**Actions**

| | |
| --- | --- |
| `toggle_play()` | Play / pause, as Space |
| `seek_zoomed(seconds)` | Seeks the enlarged tile, in seconds into its part |
| `go_to(seconds)` | Enlarges the part holding this time of the video, and seeks there |
| `add_videos(paths)` | Adds videos to the end of the playlist, leaving out those already in it; plays the first one added if nothing plays |
| `play_video(path)` | Plays this video now, adding it to the end of the playlist if it isn't in it |

**The window**

| | |
| --- | --- |
| `window` | The main window, as the parent of dialogs and widgets only |
| `zoom_slider` | The enlarged tile's time bar (a `QSlider`, milliseconds into its part), for its range and value |
| `zoom_bar_x(ms, widget)` | Where that bar shows a time, as an x in the widget's coordinates: to draw things lined up with it |
| `add_dock(dock, key_hint="")` | A `QDockWidget` on the right, and its entry in the View menu (`key_hint` is shown there). mosaic makes it closable and movable (left or right side, or tabbed with another panel) and remembers where it was, so give the dock a unique `objectName` |
| `add_control_button(icon, tip, slot)` | A button at the right end of the bottom controls; `icon` is a `QStyle.StandardPixmap` |
| `add_under_zoom_bar(widget)` | A widget under the enlarged tile's time bar, as wide as the bar |
| `set_tile_caption(n, html)` | Rich text at the bottom left of tile *n*; `""` hides it |
| `add_key_handler(handler)` | `handler(key, modifiers) -> bool`, for keys pressed outside text fields, before the player's shortcuts. True: the key is used |
| `add_playlist_style(handler)` | `handler(path) -> QColor or None`: a background for the video's entry in the playlist (and the Deleted list). The first handler with a colour wins |
| `restyle_playlist()` | Asks the playlist style handlers again for every video, after what they depend on changed |
| `add_field_key_handler(handler)` | `handler(receiver, focus, event) -> True / False / None`, for keys pressed while a text field has the focus. True: used; False: the field gets it; None: as without the handler. A key can come once per parent widget: act only when `receiver is focus` |
| `add_settings_page(title, factory)` | A page of File > Configuration (see above) |
| `settings(name)` | The plugin's own `QSettings` group |

**Between plugins**

| | |
| --- | --- |
| `provide(name, obj)` | Offers an object to other plugins |
| `service(name)` | An object another plugin provided, or None |

### Helpers

Also in `mosaic.plugins`, and part of the API like the rest:

| | |
| --- | --- |
| `clock(seconds)` | `"01:23"`, or `"1:00:00"` past an hour, as the player shows times |
| `clock_precise(seconds)` | `"01:23.4"`, to a tenth of a second |
| `parse_clock(text)` | Seconds from `"83.4"`, `"1:23.4"` or `"0:01:23.4"`; raises `ValueError` |
| `oshash(path)` | The file's OpenSubtitles hash (16 hex digits), a fingerprint many video tools identify files by |
| `expand(paths)` | The videos among the files given, and those directly inside the folders given (not their subfolders), each folder's in name order, as mosaic opens them |
| `is_video(path)` | Whether the file's extension is one of a video |
| `natural_key(path)` | A sort key by name that puts "Episode 2" before "Episode 10" |

## Testing a plugin

mosaic's test fixtures are a pytest plugin, [`mosaic.testing`](src/mosaic/testing.py). Load it in a `conftest.py` at the top of your plugin's folder (pytest accepts `pytest_plugins` only there), and add a fixture that finds your plugin in the test window and puts it back in a known state:

```python
import pytest

pytest_plugins = ["mosaic.testing"]


@pytest.fixture
def bookmarks(player):
    from mosaic.testing import running_plugin  # here: imported at the top, pytest warns

    plugin = running_plugin(player, "bookmarks")  # skips the test if it isn't installed
    plugin.bookmarks.clear()
    plugin.show_bookmarks(player.context.current_video())
    return plugin
```

A test:

```python
import pytest
from PySide6.QtCore import Qt

from mosaic.testing import landed, press

pytestmark = pytest.mark.gui


def test_b_bookmarks_the_enlarged_tile(player, bookmarks):
    player.zoom(3)
    player.seek_zoomed(2.0)
    landed(player)
    press(Qt.Key_B)
    assert bookmarks.list.count() == 1 and bookmarks.list.item(0).text() == "00:32.0"
```

Run them with mosaic's virtualenv, where your plugin is installed, from your plugin's folder:

```sh
~/dev/mosaic/.venv/bin/pip install -e "$HOME/dev/mosaic[test]"   # once: pytest and pytest-qt
~/dev/mosaic/.venv/bin/pytest
```

- The window opens in a hidden compositor that the fixtures start and stop: nothing on your screen, no sound, and settings and data in a temporary folder.
- Fixtures: `video` (a 160 s test video), `player` (one window for the whole run, with every installed plugin, put back at the start of the video, 4×4, paused, with nothing in the Deleted list, before each test).
- Helpers: `press`, `type_text`, `click`, `hover`, `enter` (the mouse over a tile), `landed` (waits until the tiles have finished seeking), `wait`, `wait_until`.
- The window is shared by all tests: undo what a test changes, or reset it in your fixture.
- The guard that asks for a smaller grid when the machine can't take it (`player.guard`) is off in the test window, since what it reads of the machine varies: no question pops up in the middle of a test.
- Mark window tests `gui`: `pytest -m "not gui"` then runs only the fast ones. Keep logic that needs no window (parsing, a server's answers) in plain functions, testable without it.

The tagger's tests ([mosaic-tagger](../mosaic-tagger)) are a larger example.

## Publishing

- In its own repository, as mosaic-tagger and mosaic-stash.
- A README saying what it does, its keys, the environment variables it reads, and the plugins it needs.
- Users install it from its folder, a git URL (`git+https://…`) or a wheel, with File > Configuration > Plugins > Install… or pip.
