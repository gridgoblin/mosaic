"""What plugins see of the player: its state, a few actions, and places in the window
where they can add things. Plugins use only this, never the window's own attributes,
so the player can change without breaking them."""

from PySide6.QtCore import QObject, QPoint, QSettings, Qt, Signal

API_VERSION = 1  # raised when a change breaks existing plugins


class Plugin:
    """Subclass it, and register the class under the "mosaic.plugins" entry point group:

        [project.entry-points."mosaic.plugins"]
        name = "package.module:PluginClass"
    """

    name = ""  # shown in the configuration; the entry point's name if empty
    api_version = API_VERSION  # the API the plugin was written for

    def setup(self, context):
        """Called once the window is built, before any video plays."""

    def shutdown(self):
        """Called when the window closes, before the process ends: save here."""


class PluginContext(QObject):
    video_changed = Signal(str)  # the video now playing; "" when there is none
    ticked = Signal()  # ten times a second while a video is loaded, after the tiles moved

    def __init__(self, player):
        super().__init__(player)
        self._player = player
        self._key_handlers = []
        self._field_key_handlers = []
        self._playlist_styles = []
        self._services = {}
        self.settings_pages = []  # (title, factory): pages of the configuration dialog

    # The window, for dialogs and docks.

    @property
    def window(self):
        return self._player

    @property
    def zoom_slider(self):
        """The enlarged tile's time bar (a QSlider), in milliseconds into its part: for
        its range and value. To line things up with it, use zoom_bar_x()."""
        return self._player.zoom_slider

    def zoom_bar_x(self, ms, widget):
        """Where the enlarged tile's time bar shows this time (ms into the part), as an x
        in widget's coordinates: to draw things lined up with the bar."""
        slider = self._player.zoom_slider
        point = slider.mapTo(self._player, QPoint(slider.value_x(ms), 0))
        return widget.mapFrom(self._player, point).x()

    # State

    def current_video(self):
        """The path of the video playing, or None."""
        current = self._player.current
        return None if current is None else current.data(Qt.UserRole)

    def duration(self):
        return self._player.duration

    def part_length(self):
        return self._player.chunk

    def parts(self):
        return self._player.parts

    def part_start(self, n):
        """Where part n starts, in seconds into the video."""
        return self._player.offsets[n]

    def tile_count(self):
        """Tiles that exist, including those hidden beyond the grid (n >= parts())."""
        return len(self._player.mosaic.tiles)

    def tile_time(self, n):
        """Tile n's time in seconds into the video, or None before it has one."""
        return self._player.times[n] if n < len(self._player.times) else None

    def zoomed_tile(self):
        return self._player.mosaic.zoomed

    def hovered_tile(self):
        """The tile under the mouse, or None."""
        n = self._player.mosaic.hovered
        return n if n is not None and n < self._player.parts else None

    def playing(self):
        return self._player.playing

    def last_clicked_list(self):
        """The list or table clicked last in the window: what Delete acts on."""
        return self._player.last_list

    # Actions

    def toggle_play(self):
        self._player.toggle_play()

    def seek_zoomed(self, seconds):
        """Seeks the enlarged tile, in seconds into its part."""
        if self._player.mosaic.zoomed is not None:
            self._player.seek_zoomed(seconds)

    def go_to(self, seconds):
        """Enlarges the part holding this time of the video, and seeks there."""
        self._player.go_to(seconds)

    def add_videos(self, paths):
        """Adds videos (paths) to the end of the playlist, leaving out those already in it,
        and plays the first one added if nothing is playing."""
        self._player.add_videos(list(paths))

    def play_video(self, path):
        """Plays this video now, adding it to the end of the playlist if it isn't in it."""
        self._player.play_path(path)

    # The window

    def add_dock(self, dock, key_hint=""):
        """Adds a dock on the right, and its show / hide entry to the View menu."""
        self._player.add_plugin_dock(dock, key_hint)

    def add_control_button(self, icon, tip, slot):
        """A button at the right end of the bottom controls; icon is a QStyle.StandardPixmap."""
        self._player.add_control_button(icon, tip, slot)

    def add_under_zoom_bar(self, widget):
        """A widget under the enlarged tile's time bar, as wide as the bar."""
        self._player.add_under_zoom_bar(widget)

    def set_tile_caption(self, n, html):
        """Rich text at the bottom left of tile n; "" hides it."""
        self._player.mosaic.set_caption(n, html)

    def add_key_handler(self, handler):
        """handler(key, modifiers) -> bool, for keys pressed outside text fields. Called
        before the player's own shortcuts: True means the key is used."""
        self._key_handlers.append(handler)

    def add_field_key_handler(self, handler):
        """handler(receiver, focus, event) -> True, False or None, for keys pressed while
        a text field of the window has the focus (Shift included, alone). True: the key is
        used; False: the field gets it; None: the player decides, as without a handler.
        The receiver is the widget the key is being delivered to: a field passes keys it
        doesn't use on to its parents, so a handler can be called again for one press."""
        self._field_key_handlers.append(handler)

    def add_playlist_style(self, handler):
        """handler(path) -> QColor or None: a background for the video's entry in the
        playlist (None: the usual one; the first handler with a colour wins). Asked when
        a video is added, and for every video on restyle_playlist()."""
        self._playlist_styles.append(handler)
        self._player.restyle_playlist()

    def restyle_playlist(self):
        """Asks the playlist style handlers again, for every video: after what they
        depend on changed."""
        self._player.restyle_playlist()

    def add_settings_page(self, title, factory):
        """factory(parent) -> QWidget: a page of File > Configuration, made each time the
        dialog opens. A page with a save() method has it called when OK is pressed."""
        self.settings_pages.append((title, factory))

    def settings(self, plugin_name):
        """The plugin's own settings, in the player's settings file."""
        settings = QSettings("mosaic", "mosaic")
        settings.beginGroup(f"plugins/{plugin_name}")
        return settings

    # Between plugins

    def provide(self, name, service):
        """Offers an object to other plugins under this name."""
        self._services[name] = service

    def service(self, name):
        """An object another plugin provided, or None."""
        return self._services.get(name)

    # Called by the player

    def handle_key(self, key, modifiers):
        return any(handler(key, modifiers) for handler in self._key_handlers)

    def playlist_background(self, path):
        for handler in self._playlist_styles:
            colour = handler(path)
            if colour is not None:
                return colour
        return None

    def handle_field_key(self, receiver, focus, event):
        for handler in self._field_key_handlers:
            used = handler(receiver, focus, event)
            if used is not None:
                return used
        return None
