"""The main window: playlist, grid, zoom, keys and sync."""

import os
import subprocess
import sys
import time

from mpv import MPV
from PySide6.QtCore import QEvent, QPoint, QSettings, Qt, QTimer
from PySide6.QtGui import QAction, QBrush, QKeySequence, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView,
    QAbstractSpinBox,
    QApplication,
    QDockWidget,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSlider,
    QSpinBox,
    QStyle,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import config, resources
from .guard import Guard
from .media import (
    VIDEO_EXTENSIONS,
    clock,
    clock_precise,
    expand,
    file_size,
    move_to_trash,
    probe_video,
    size_text,
)
from .plugins import installer, loader
from .plugins.api import PluginContext
from .thumbnails import Thumbnailer
from .tiles import (
    DEFAULT_GRID,
    HWDEC,
    MAX_PARTS,
    RESIZING_HWDEC,
    Mosaic,
    Tile,
    decode_size,
    grid_shape,
    parse_grid,
    send,
)  # fmt: skip
from .widgets import GridPicker, Preview, SeekSlider, button, grid_icon, keep_open_on_toggle

PRESETS = {Qt.Key_3: (3, 3), Qt.Key_4: (4, 4), Qt.Key_5: (5, 5)}  # keys for square grids
GRID_PICKER_SIZE = 6  # the grid button's picker: 6 rows of 6 cells


SEEK_STEP = 5.0  # seconds, for the arrow keys


FINE_STEP = 0.5  # seconds, for Shift and the arrow keys
AT_EDGE = 0.1  # seconds: this close to a part's start (end), ← (→) goes on in the previous (next) part


VOLUME_STEP = 5  # percent, for the up and down keys and the mouse wheel


DRIFT_RESEEK = 0.5  # seconds off before a tile is seeked back in sync


DRIFT_NUDGE = 0.04  # seconds off before a tile's speed is adjusted


SEEK_LANDED = 0.25  # seconds from its target when a tile counts as landed


SEEK_TIMEOUT = 15.0  # seconds after which the tiles start again anyway; a new tile


# takes about 0.3 s to start its decoder, one after the other
EDGE_TIME = 10.0  # seconds near the end (start) of a part when the next (previous) part's


# button shows over the enlarged tile; a fifth of the part at most
UNREADABLE = Qt.UserRole + 1  # playlist items ffprobe couldn't read


LISTED_NAMES = 15  # file names listed in the confirmation before "and n more"


def delete_message(paths):
    """The question asked before moving files to the trash."""
    count = len(paths)
    names = [os.path.basename(path) for path in paths[:LISTED_NAMES]]
    if count > LISTED_NAMES:
        names.append(f"and {count - LISTED_NAMES} more")
    size = size_text(sum(file_size(path) for path in paths))
    what = "this file" if count == 1 else f"these {count} files"
    return f"Move {what} ({size}) to the trash?\n\n" + "\n".join(names)


def confirm_delete(parent, paths):
    """Asks before moving files to the trash; No is the default. Tests replace it."""
    box = QMessageBox(QMessageBox.Warning, "Delete files", delete_message(paths),
                      QMessageBox.Yes | QMessageBox.No, parent)  # fmt: skip
    box.setInformativeText("They can be recovered from the trash.")
    box.setDefaultButton(QMessageBox.No)
    box.button(QMessageBox.Yes).setText("Move to the trash")
    return box.exec() == QMessageBox.Yes


def report_not_deleted(parent, paths):
    """Says which files couldn't be moved to the trash. Tests replace it."""
    names = "\n".join(os.path.basename(path) for path in paths)
    QMessageBox.warning(parent, "Delete files", f"These files couldn't be moved to the trash:\n\n{names}")


class Player(QMainWindow):
    def __init__(self, videos, grid=None, plugins=None, mpv_options=None, guard=True):
        """plugins: {name: plugin class} to start instead of the installed ones (tests).
        mpv_options: more options for every tile's mpv (tests: no sound device).
        guard: whether to watch that the grid fits the machine (see guard.py)."""
        super().__init__()
        self.mpv_options = mpv_options or {}
        self.settings = QSettings("mosaic", "mosaic")
        self.current = None  # the playlist item playing
        self.duration = 0.0
        self.chunk = 0.0
        self.rows, self.cols = grid or self.saved_grid()
        self.parts = self.rows * self.cols
        self.offsets = [0.0] * self.parts
        self.volume = int(self.settings.value("volume", 80))
        self.muted = self.settings.value("muted", False, type=bool)
        # One mpv player per tile. With fewer parts, the extra players are stopped
        # rather than destroyed: freeing one takes a fraction of a second.
        self.players = []
        # mpv reports each tile's time and whether it is seeking from its own thread:
        # reading them from the Qt thread would wait while a tile opens a file.
        self.times = []
        self.hwdec = []  # each tile's hardware decoder ("no": on the processor)
        # Each tile's size its video is decoded at (None: the video's own, or nothing
        # loaded); see decode_size.
        self.decoded_sizes = []
        self.drop_counts = []  # each tile's frames dropped: [by the output, by the decoder]
        self.video_info = None  # the current video's duration, frame size and frame rate
        # The video the tiles hold, whose memory they keep until they open another,
        # even when it is no longer the current one (removed, deleted).
        self.loaded_info = None
        # Whether the tiles decode it at their own size, not the video's: only when the
        # grid wouldn't fit otherwise (see Guard.should_resize).
        self.resizing = False
        # A second decoder (the processor's graphics) for the tiles the NVIDIA card can't
        # decode in time: the last second_tiles of the grid (see Guard.second_tiles).
        # mosaic's own VA-API goes to its driver: the NVIDIA tiles decode through CUDA.
        self.second = resources.second_decoder()
        if self.second is not None:
            os.environ["LIBVA_DRIVER_NAME"] = self.second.driver
        self.second_tiles = 0
        self.guard = Guard(self, enabled=guard)
        self.tile_seeking = []
        self.tile_ended = []  # stopped on the file's last frame (the last part only)
        self.playing = False
        self.seeking = False  # all tiles wait, paused, until every one has landed
        self.seek_targets = []
        # Files waiting for their tile's renderer, by tile: opened without one, mpv
        # plays the file without its video.
        self.pending_loads = {}
        self.seek_started = 0.0
        # While a tile is enlarged, the others pause to save power, but the grid's time
        # goes on while it plays: grid_time, as of grid_clock (time.monotonic()).
        self.grid_time = 0.0
        self.grid_clock = 0.0
        self.last_folder = self.settings.value("last_folder", os.getcwd())
        self.closing = False
        self.zoom_seek = (None, 0.0, 0.0)  # the zoomed tile's last seek: tile, time, when
        self.restart_command = None  # set by restart(): main() starts mosaic again
        self.last_list = None  # the list or table clicked last: what Delete acts on
        # For each playlist item moved to the Deleted list, the items before and after
        # it then: where Restore puts it back. {id(item): (item, before, after)}: items
        # aren't hashable, and keeping the item keeps its id. Never forgotten, so that
        # the chain from one item to the next holds while some of them are deleted.
        self.neighbours = {}

        self.resize(1800, 960)
        self.restore_window_size()
        self.setAcceptDrops(True)
        style = self.style()

        self.mosaic = Mosaic(self)
        self.mosaic.wheel.connect(lambda steps: self.set_volume(self.volume + steps * VOLUME_STEP))
        self.mosaic.next_button.clicked.connect(lambda: self.zoom_neighbour(1))
        self.mosaic.previous_button.clicked.connect(lambda: self.zoom_neighbour(-1))
        self.add_tiles(self.parts)
        self.mosaic.rows, self.mosaic.cols = self.rows, self.cols
        self.mosaic.parts = self.parts
        QTimer.singleShot(0, self.mosaic.reveal_next)
        self.previous_button = button(
            QStyle.SP_MediaSkipBackward, "Previous video (P)", self.play_previous, style
        )
        self.play_button = button(QStyle.SP_MediaPlay, "Play / pause (Space)", self.toggle_play, style)
        self.next_button = button(QStyle.SP_MediaSkipForward, "Next video (N)", self.play_next, style)
        # Two time bars seek the grid: the whole video, one segment and handle per part,
        # and below it a single part, whose handle goes n times faster.
        self.slider = SeekSlider(Qt.Horizontal)
        self.slider.set_segments(self.parts)
        self.slider.setToolTip("The whole video: one segment per part, each with its tile's place")
        self.part_slider = SeekSlider(Qt.Horizontal)
        self.part_slider.setToolTip("One part")
        self.grid_sliders = (self.slider, self.part_slider)
        for slider, other in ((self.slider, self.part_slider), (self.part_slider, self.slider)):
            slider.setFocusPolicy(Qt.NoFocus)
            slider.sliderMoved.connect(other.setValue)  # the other follows a drag
            slider.sliderMoved.connect(lambda ms: self.seek_all(ms / 1000, exact=False))
            slider.sliderReleased.connect(lambda slider=slider: self.seek_all(slider.value() / 1000))
        self.time_label = QLabel()
        self.time_label.setMinimumWidth(260)
        self.time_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)

        self.mute_button = button(QStyle.SP_MediaVolume, "Mute (M)", self.toggle_mute, style)
        self.volume_slider = QSlider(Qt.Horizontal)
        self.volume_slider.setFocusPolicy(Qt.NoFocus)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setFixedWidth(110)
        self.volume_slider.setToolTip(
            "Volume (↑ / ↓, or the mouse wheel over the video)\n"
            "The sound comes from the enlarged video"
        )
        self.volume_slider.valueChanged.connect(self.set_volume)
        self.volume_label = QLabel()
        self.volume_label.setFixedWidth(40)

        # The grid: rows x columns, as many parts as cells. A button shows it; clicking
        # it opens a 6x6 picker. A wide screen fits more columns than rows.
        self.grid_button = QToolButton()
        self.grid_button.setFocusPolicy(Qt.NoFocus)
        self.grid_button.setIcon(grid_icon(self.grid_button.palette().color(QPalette.ButtonText)))
        self.grid_button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.grid_button.setToolTip(
            f"The grid: rows × columns, as many parts as cells (up to {MAX_PARTS}). Click to choose.\n"
            "3, 4, 5: a 3×3, 4×4 or 5×5 grid"
        )
        self.grid_picker = GridPicker(GRID_PICKER_SIZE, MAX_PARTS, self)
        self.grid_picker.picked.connect(lambda rows, cols: self.set_grid(rows, cols))
        self.grid_button.clicked.connect(lambda: self.grid_picker.open((self.rows, self.cols), self.grid_button))
        self.show_grid()

        # The zoomed tile's own time bar, shown only while a tile is zoomed.
        self.zoom_title = QLabel()
        self.zoom_title.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.zoom_slider = SeekSlider(Qt.Horizontal)
        self.zoom_slider.setFocusPolicy(Qt.NoFocus)
        self.zoom_slider.sliderMoved.connect(lambda ms: self.seek_zoomed(ms / 1000, exact=False))
        self.zoom_slider.sliderReleased.connect(
            lambda: self.seek_zoomed(self.zoom_slider.value() / 1000)
        )
        self.zoom_time_label = QLabel()
        self.zoom_time_label.setMinimumWidth(260)
        self.zoom_time_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.zoom_slider.hovered.connect(self.preview_at)
        self.thumbnailer = Thumbnailer(self)
        self.thumbnailer.ready.connect(self.show_thumbnail)
        zoom_controls = QGridLayout()
        zoom_controls.setContentsMargins(0, 6, 0, 0)
        zoom_controls.setHorizontalSpacing(0)
        zoom_controls.setVerticalSpacing(0)
        zoom_header = QHBoxLayout()  # above the bar, which takes the full width
        zoom_header.setContentsMargins(0, 0, 0, 0)
        zoom_header.addWidget(self.zoom_title)
        zoom_header.addStretch(1)
        zoom_header.addWidget(self.zoom_time_label)
        zoom_controls.addLayout(zoom_header, 0, 0, 1, 3)
        zoom_controls.addWidget(self.zoom_slider, 1, 1)
        zoom_controls.setColumnStretch(1, 1)
        self.zoom_controls = zoom_controls  # lined up with the bar below: align_zoom_bar
        self.zoom_bar = QWidget()
        self.zoom_bar.setLayout(zoom_controls)
        self.zoom_bar.hide()

        self.playlist = QListWidget()
        self.playlist.setFocusPolicy(Qt.NoFocus)
        self.playlist.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.playlist.setDragDropMode(QAbstractItemView.InternalMove)
        self.playlist.itemActivated.connect(self.open_item)
        add_files = QPushButton("Add files…")
        add_files.setToolTip("Add videos (Ctrl+O)")
        add_files.clicked.connect(self.choose_files)
        add_folder = QPushButton("Add folder…")
        add_folder.clicked.connect(self.choose_folder)
        remove = QPushButton("Remove")
        remove.setToolTip("Remove the selected videos from the playlist; the files stay (Delete).\n"
                          "Ctrl+Delete puts them in the Deleted list instead, to delete their files")
        remove.clicked.connect(self.remove_selected)
        for b in (add_files, add_folder, remove):
            b.setFocusPolicy(Qt.NoFocus)
        playlist_buttons = QHBoxLayout()
        playlist_buttons.addWidget(add_files)
        playlist_buttons.addWidget(add_folder)
        playlist_buttons.addWidget(remove)

        # Videos waiting to be deleted: Ctrl+Delete in the playlist moves them here, and only
        # the red Delete button moves their files to the trash, after asking.
        self.deleted = QListWidget()
        self.deleted.setFocusPolicy(Qt.NoFocus)
        self.deleted.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.deleted_title = QLabel()
        self.deleted_title.setToolTip(
            "Videos waiting to be deleted: their files stay until the red Delete button.\n"
            "Delete or Restore puts the selected ones back in the playlist."
        )
        restore = QPushButton("Restore")
        restore.setToolTip("Put the selected videos back in the playlist (Delete)")
        restore.clicked.connect(self.restore_selected)
        self.delete_button = QPushButton("Delete")
        self.delete_button.setToolTip("Move these files to the trash, after asking")
        self.delete_button.setStyleSheet(
            "QPushButton { background-color: #c62828; color: white; font-weight: bold; }"
        )
        self.delete_button.clicked.connect(self.delete_files)
        for b in (restore, self.delete_button):
            b.setFocusPolicy(Qt.NoFocus)
        deleted_buttons = QHBoxLayout()
        deleted_buttons.addWidget(restore)
        deleted_buttons.addStretch(1)
        deleted_buttons.addWidget(self.delete_button)
        deleted_layout = QVBoxLayout()
        deleted_layout.setContentsMargins(0, 8, 0, 0)
        deleted_layout.addWidget(self.deleted_title)
        deleted_layout.addWidget(self.deleted, 1)
        deleted_layout.addLayout(deleted_buttons)
        self.deleted_section = QWidget()
        self.deleted_section.setLayout(deleted_layout)
        self.show_deleted()

        playlist_layout = QVBoxLayout()
        playlist_layout.setContentsMargins(4, 4, 4, 4)
        playlist_layout.addWidget(self.playlist, 2)
        playlist_layout.addLayout(playlist_buttons)
        playlist_layout.addWidget(self.deleted_section, 1)
        playlist_panel = QWidget()
        playlist_panel.setLayout(playlist_layout)
        self.playlist_dock = QDockWidget("Playlist", self)
        self.playlist_dock.setObjectName("playlist")
        self.playlist_dock.setFocusPolicy(Qt.NoFocus)
        self.playlist_dock.setWidget(playlist_panel)
        self.setDockOptions(QMainWindow.AnimatedDocks | QMainWindow.AllowTabbedDocks | QMainWindow.AllowNestedDocks)
        self.place_dock(self.playlist_dock)
        self.playlist_dock.setVisible(len(videos) != 1)
        playlist_toggle = button(
            QStyle.SP_FileDialogListView, "Show / hide the playlist (L)", self.toggle_playlist, style
        )

        controls = QHBoxLayout()
        controls.setContentsMargins(8, 6, 8, 6)
        controls.addWidget(self.previous_button)
        controls.addWidget(self.play_button)
        controls.addWidget(self.next_button)
        controls.addStretch(1)
        controls.addWidget(self.time_label)
        controls.addSpacing(12)
        controls.addWidget(self.grid_button)
        controls.addSpacing(12)
        controls.addWidget(self.mute_button)
        controls.addWidget(self.volume_slider)
        controls.addWidget(self.volume_label)
        controls.addWidget(playlist_toggle)
        self.controls = controls  # plugins add their buttons at its end
        layout = QVBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.mosaic, 1)
        layout.addWidget(self.zoom_bar)
        bars = QVBoxLayout()  # the grid's time bars, across the full width
        bars.setContentsMargins(8, 6, 8, 0)
        bars.setSpacing(2)
        bars.addWidget(self.slider)
        bars.addWidget(self.part_slider)
        layout.addLayout(bars)
        layout.addLayout(controls)
        central = QWidget()
        central.setLayout(layout)
        self.setCentralWidget(central)
        self.preview = Preview(central)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.drift_timer = QTimer(self)
        self.drift_timer.timeout.connect(self.correct_drift)
        self.pending = videos
        self.build_menus()
        self.context = PluginContext(self)
        disabled = config.disabled_plugins(self.settings)
        self.plugin_infos = loader.load(self.context, disabled, plugins)
        self.restore_dock_layout()
        self.set_volume(self.volume, unmute=False)
        self.show_nothing()

    def build_menus(self):
        menus = self.menuBar()
        file = menus.addMenu("&File")
        self.add_action(file, "Add files…", self.choose_files, QKeySequence("Ctrl+O"))
        self.add_action(file, "Add folder…", self.choose_folder)
        file.addSeparator()
        self.add_action(file, "Configuration…", self.configure, QKeySequence("Ctrl+,"))
        file.addSeparator()
        self.add_action(file, "Quit\tQ", self.close)
        self.view_menu = view = menus.addMenu("&View")
        playlist = self.playlist_dock.toggleViewAction()
        playlist.setText("Playlist\tL")
        view.addAction(playlist)
        self.dock_actions_end = view.addSeparator()  # plugins' docks go before it
        self.add_action(view, "Full screen\tF", self.toggle_full_screen)
        grids = view.addMenu("Grid")
        for menu in (file, view, grids):
            keep_open_on_toggle(menu)
        for key, (rows, cols) in PRESETS.items():
            self.add_action(grids, f"{rows}×{cols}\t{rows}", lambda rows=rows, cols=cols: self.set_grid(rows, cols))
        playback = menus.addMenu("&Playback")
        self.add_action(playback, "Play / pause\tSpace", self.toggle_play)
        self.add_action(playback, "Next video\tN", self.play_next)
        self.add_action(playback, "Previous video\tP", self.play_previous)
        self.add_action(playback, "Mute\tM", self.toggle_mute)
        keep_open_on_toggle(playback)

    def add_action(self, menu, text, slot, shortcut=None):
        """A menu entry. The keys after a tab in its text are only shown: the window's
        key filter handles them, so they work even where Qt shortcuts wouldn't."""
        action = QAction(text, self)
        if shortcut is not None:
            action.setShortcut(shortcut)
            self.addAction(action)  # works in full screen too, with the menu bar hidden
        action.triggered.connect(lambda checked=False: slot())
        menu.addAction(action)
        return action

    def configure(self):
        config.ConfigDialog(self, self.plugin_infos, self.context.settings_pages, restart=self.restart).exec()

    def restart(self):
        """Closes the window (saving as on quitting), then main() starts mosaic again
        with the same playlist: how installed or uninstalled plugins take effect."""
        self.restore(self.deleted_items())  # not deleted: back in the playlist
        videos = [self.playlist.item(i).data(Qt.UserRole) for i in range(self.playlist.count())]
        self.restart_command = installer.restart_command(videos)
        self.close()

    def toggle_full_screen(self):
        self.showNormal() if self.isFullScreen() else self.showFullScreen()

    def changeEvent(self, event):
        if event.type() == QEvent.WindowStateChange:
            self.menuBar().setVisible(not self.isFullScreen())  # all the screen for the video
        super().changeEvent(event)

    # Places for plugins (see PluginContext)

    def place_dock(self, dock):
        """A panel on the right, which can be dragged by its title to the left or right
        side, or onto another panel to share its place as tabs."""
        dock.setFeatures(QDockWidget.DockWidgetClosable | QDockWidget.DockWidgetMovable)
        dock.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self.addDockWidget(Qt.RightDockWidgetArea, dock)

    def restore_dock_layout(self):
        """Puts the panels back where they were last time: side, order, tabs, sizes.
        Whether each one shows stays up to its owner (the playlist, each plugin)."""
        layout = self.settings.value("dock_layout")
        if not layout:
            return
        docks = self.findChildren(QDockWidget)
        hidden = {dock: dock.isHidden() for dock in docks}
        self.restoreState(layout)
        for dock in docks:
            dock.setHidden(hidden[dock])

    def restore_window_size(self):
        """The window's size (and maximized or not) of last time, if any."""
        geometry = self.settings.value("window_geometry")
        if geometry:
            self.restoreGeometry(geometry)

    def save_window_size(self):
        """Not in full screen: the next start opens in a window, at the last size it had."""
        if not self.isFullScreen():
            self.settings.setValue("window_geometry", self.saveGeometry())

    def save_dock_layout(self):
        self.settings.setValue("dock_layout", self.saveState())

    def add_plugin_dock(self, dock, key_hint=""):
        self.place_dock(dock)
        action = dock.toggleViewAction()
        action.setText(dock.windowTitle() + (f"\t{key_hint}" if key_hint else ""))
        self.view_menu.insertAction(self.dock_actions_end, action)

    def add_control_button(self, icon, tip, slot):
        self.controls.addWidget(button(icon, tip, slot, self.style()))

    def add_under_zoom_bar(self, widget):
        self.zoom_controls.addWidget(widget, self.zoom_controls.rowCount(), 1)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        QTimer.singleShot(0, self.align_zoom_bar)  # once the controls are laid out

    def align_zoom_bar(self):
        """Lines the enlarged tile's time bar up with the grid's, below it."""
        left = self.slider.x()
        right = self.slider.parentWidget().width() - self.slider.geometry().right() - 1
        if self.zoom_controls.contentsMargins().left() != left or self.zoom_controls.contentsMargins().right() != right:
            self.zoom_controls.setContentsMargins(max(left, 0), 6, max(right, 0), 0)

    def start(self):
        self.timer.start(100)
        self.drift_timer.start(500)
        self.add_videos(self.pending)

    @property
    def active(self):
        """The players of the tiles shown."""
        return self.players[: self.parts]

    def add_tiles(self, count):
        """Makes sure there are at least count players and tiles."""
        while len(self.players) < count:
            n = len(self.players)
            player = MPV(
                vo="libmpv",
                hwdec=HWDEC,  # or RESIZING_HWDEC, set for each video (see open_in_tile)
                # Fewer decoded frames kept ahead on the card: 6 by default, about 200
                # MiB a 4K tile, for nothing visible.
                hwdec_extra_frames=1,
                **({"vaapi_device": self.second.device} if self.second is not None else {}),
                input_default_bindings=False,
                osc=False,
                keep_open="always",
                hr_seek="yes",
                mute=True,
                pause=True,
                volume=self.volume,
                **self.mpv_options,
            )
            self.times.append(None)
            self.hwdec.append(None)
            self.decoded_sizes.append(None)
            self.drop_counts.append([0, 0])
            self.tile_seeking.append(False)
            self.tile_ended.append(False)
            player.observe_property("time-pos", lambda _, value, n=n: self.times.__setitem__(n, value))
            player.observe_property(
                "seeking", lambda _, value, n=n: self.tile_seeking.__setitem__(n, bool(value))
            )
            player.observe_property("hwdec-current", lambda _, value, n=n: self.hwdec.__setitem__(n, value))
            for i, name in enumerate(("frame-drop-count", "decoder-frame-drop-count")):
                player.observe_property(
                    name, lambda _, value, n=n, i=i: self.drop_counts[n].__setitem__(i, value or 0)
                )
            player.observe_property(
                "eof-reached", lambda _, value, n=n: self.tile_ended.__setitem__(n, bool(value))
            )
            self.players.append(player)
            tile = Tile(self.mosaic, n, player)
            tile.clicked.connect(self.tile_clicked)
            tile.ready.connect(self.tile_ready)
            self.mosaic.tiles.append(tile)

    def saved_grid(self):
        try:
            return parse_grid(str(self.settings.value("grid", "")))
        except ValueError:
            # Before rows and columns, only a number of parts was saved.
            parts = int(self.settings.value("parts", 0) or 0)
            return grid_shape(parts) if 1 <= parts <= MAX_PARTS else DEFAULT_GRID

    def show_grid(self):
        """Shows the grid on its button."""
        self.grid_button.setText(f"{self.rows}×{self.cols}")

    def set_grid(self, rows, cols, check=True, reload=True):
        """Changes the grid, staying at the same point in the parts: halfway through
        stays halfway through. check: first ask, if the grid is too large for the
        video (see guard.py). reload: load the current video into the new grid."""
        rows = min(max(int(rows), 1), MAX_PARTS)
        cols = min(max(int(cols), 1), MAX_PARTS // rows)
        if (rows, cols) == (self.rows, self.cols):
            self.show_grid()
            return
        if check:
            self.guard.before_grid(
                rows, cols, lambda grid: self.set_grid(*(grid or (rows, cols)), check=False, reload=reload)
            )
            return
        self.rows, self.cols = rows, cols
        self.show_grid()
        self.mosaic.rows, self.mosaic.cols = rows, cols
        parts = rows * cols
        if parts == self.parts:
            self.mosaic.relayout()  # the same parts, laid out differently
            for n in range(parts):
                self.redecode(n)
            return
        fraction = self.position() / self.chunk if self.current is not None and self.chunk else 0.0
        self.unzoom_without_seeking()
        self.parts = parts
        self.add_tiles(parts)
        for n, player in enumerate(self.players[parts:], parts):
            self.pending_loads.pop(n, None)
            send(player, "stop")
        self.mosaic.parts = parts
        self.mosaic.relayout()
        self.mosaic.reveal_next()
        if self.current is not None and reload:
            self.load(self.current.data(Qt.UserRole), fraction, self.playing)

    def add_videos(self, videos):
        """Appends videos to the playlist. If nothing plays, opens the first one: it plays
        when it came alone, and waits paused when several came at once (to look through
        them first)."""
        known = {self.playlist.item(i).data(Qt.UserRole) for i in range(self.playlist.count())}
        first = None
        added = 0
        for path in videos:
            if path in known:
                continue
            known.add(path)
            item = QListWidgetItem(os.path.basename(path))
            item.setData(Qt.UserRole, path)
            item.setToolTip(path)
            self.style_item(item)
            self.playlist.addItem(item)
            added += 1
            if first is None:
                first = item
        if self.current is None and first is not None:
            self.open_item(first, playing=added == 1)

    def style_item(self, item):
        """The entry's background, as the plugins want it (context.add_playlist_style)."""
        colour = self.context.playlist_background(item.data(Qt.UserRole))
        item.setBackground(QBrush(colour) if colour is not None else QBrush())

    def restyle_playlist(self):
        for videos in (self.playlist, self.deleted):
            for i in range(videos.count()):
                self.style_item(videos.item(i))

    def play_path(self, path):
        """Plays this video, adding it to the playlist first if it isn't in it."""
        self.add_videos([path])
        for i in range(self.playlist.count()):
            item = self.playlist.item(i)
            if item.data(Qt.UserRole) == path:
                if item is not self.current:
                    self.open_item(item)
                return

    def choose_files(self):
        patterns = " ".join(f"*{ext}" for ext in sorted(VIDEO_EXTENSIONS))
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Add videos", self.last_folder, f"Videos ({patterns})"
        )
        if paths:
            self.last_folder = os.path.dirname(paths[0])
            self.add_videos(expand(paths))

    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Add a folder of videos", self.last_folder)
        if folder:
            self.last_folder = folder
            self.add_videos(expand([folder]))

    def remove_selected(self):
        selected = self.playlist.selectedItems()
        if not selected:
            return
        next_row = None
        if self.current in selected:
            next_row = self.playlist.row(self.current)
            next_row -= sum(1 for item in selected if self.playlist.row(item) < next_row)
            self.current = None
        for item in selected:
            self.playlist.takeItem(self.playlist.row(item))
        if next_row is not None:
            if self.playlist.count():
                self.open_item(self.playlist.item(min(next_row, self.playlist.count() - 1)))
            else:
                self.show_nothing()

    # The Deleted list

    def in_playlist(self, item):
        return item is not None and item.listWidget() is self.playlist

    def deleted_items(self):
        return [self.deleted.item(i) for i in range(self.deleted.count())]

    def show_deleted(self):
        """The Deleted section, hidden while it is empty."""
        count = self.deleted.count()
        self.deleted_title.setText(f"<b>Deleted ({count})</b>: kept until you click Delete")
        self.deleted_section.setVisible(count > 0)

    def move_to_deleted(self):
        """Moves the videos selected in the playlist to the Deleted list. Their files
        stay until the Delete button; the one playing goes on playing."""
        selected = sorted(self.playlist.selectedItems(), key=self.playlist.row)
        if not selected:
            return
        for item in selected:
            row = self.playlist.row(item)
            before = self.playlist.item(row - 1) if row > 0 else None
            after = self.playlist.item(row + 1)
            # A video moved earlier from right after this one comes after it again.
            for waiting in self.deleted_items():
                if self.neighbours.get(id(waiting), (None, None))[1] is item:
                    after = waiting
                    break
            self.neighbours[id(item)] = (item, before, after)
        for item in selected:
            self.playlist.takeItem(self.playlist.row(item))
            item.setSelected(False)
            self.deleted.addItem(item)
        self.show_deleted()

    def restore_row(self, item):
        """Where a video of the Deleted list goes back: before the video that came after
        it, or the next one still in the playlist; at the end without one."""
        seen = set()
        follower = self.neighbours.get(id(item), (item, None, None))[2]
        while follower is not None and not self.in_playlist(follower) and id(follower) not in seen:
            seen.add(id(follower))
            follower = self.neighbours.get(id(follower), (follower, None, None))[2]
        return self.playlist.row(follower) if self.in_playlist(follower) else self.playlist.count()

    def restore(self, items):
        for item in items:
            row = self.restore_row(item)
            self.deleted.takeItem(self.deleted.row(item))
            item.setSelected(False)
            self.playlist.insertItem(row, item)
        self.show_deleted()

    def restore_selected(self):
        self.restore(sorted(self.deleted.selectedItems(), key=self.deleted.row))

    def delete_files(self):
        """Moves the files of the Deleted list to the trash, after asking. Those that
        can't be moved stay in the list. When the video playing goes, the next one plays."""
        items = self.deleted_items()
        if not items or not confirm_delete(self, [item.data(Qt.UserRole) for item in items]):
            return
        next_row = self.restore_row(self.current) if self.current in items else None
        failed = []
        for item in items:
            if not move_to_trash(item.data(Qt.UserRole)):
                failed.append(item.data(Qt.UserRole))
                continue
            self.deleted.takeItem(self.deleted.row(item))
            if item is self.current:
                self.current = None
        self.show_deleted()
        if next_row is not None and self.current is None:
            if self.playlist.count():
                self.open_item(self.playlist.item(min(next_row, self.playlist.count() - 1)))
            else:
                self.show_nothing()
        if failed:
            report_not_deleted(self, failed)

    def play_next(self, step=1):
        count = self.playlist.count()
        if count == 0:
            return
        if self.current is None:
            row = -step
        elif self.in_playlist(self.current):
            row = self.playlist.row(self.current)
        else:
            # Waiting in the Deleted list: the next video is the one at its place.
            row = self.restore_row(self.current) - (1 if step > 0 else 0)
        # Paused, the next video waits paused too, at its start.
        self.open_item(self.playlist.item((row + step) % count), playing=self.playing or self.current is None)

    def play_previous(self):
        self.play_next(-1)

    def toggle_playlist(self):
        self.playlist_dock.setVisible(not self.playlist_dock.isVisible())

    def open_item(self, item, playing=True):
        """Plays a playlist item (or opens it paused), skipping to the next one if it
        can't be read."""
        path = item.data(Qt.UserRole)
        try:
            info = probe_video(path)
        except (subprocess.CalledProcessError, KeyError, ValueError):
            item.setData(UNREADABLE, True)
            item.setForeground(Qt.gray)
            item.setToolTip(f"{path}\nCan't be read as a video")
            print(f"mosaic: {path}: can't be read as a video", file=sys.stderr)
            readable = [
                self.playlist.item(i)
                for i in range(self.playlist.count())
                if not self.playlist.item(i).data(UNREADABLE)
            ]
            if readable:
                row = self.playlist.row(item)
                later = [i for i in readable if self.playlist.row(i) > row]
                self.open_item((later or readable)[0], playing)
            elif self.current is None:
                self.show_nothing()
            return
        self.guard.before_open(
            info, os.path.basename(path), lambda grid: self.open_probed(item, info, playing, grid)
        )

    def open_probed(self, item, info, playing, grid=None):
        """Opens a playlist item whose video was probed, in grid if given."""
        path = item.data(Qt.UserRole)
        if grid is not None:
            self.set_grid(*grid, check=False, reload=False)
        self.unzoom_without_seeking()
        if self.current is not None:
            font = self.current.font()
            font.setBold(False)
            self.current.setFont(font)
        self.current = item
        font = item.font()
        font.setBold(True)
        item.setFont(font)
        self.playlist.scrollToItem(item)

        self.duration = info.duration
        self.video_info = info
        self.setWindowTitle(f"Mosaic · {os.path.basename(path)}")
        self.load(path, 0.0, playing)
        self.context.video_changed.emit(path)

    def load(self, path, fraction, playing):
        """Loads the current video into the tiles, each at fraction of its part."""
        self.chunk = self.duration / self.parts
        self.offsets = [n * self.chunk for n in range(self.parts)]
        for slider in self.grid_sliders:
            slider.setRange(0, int(self.chunk * 1000))
        self.slider.set_segments(self.parts)  # one handle per part, split by black lines
        # Decided before loaded_info changes: the memory held is the old video's.
        self.resizing = self.guard.should_resize(self.video_info, self.rows, self.cols)
        self.second_tiles = self.guard.second_tiles(self.video_info, self.rows, self.cols)
        self.loaded_info = self.video_info
        self.zoom_slider.setRange(0, int(self.chunk * 1000))
        t = fraction * self.chunk
        self.start_seeking(offset + t for offset in self.offsets)  # they start together
        for n, target in enumerate(self.seek_targets):
            if self.mosaic.tiles[n].render_context is None:
                self.pending_loads[n] = (path, target)
            else:
                self.open_in_tile(n, path, target)
        self.set_playing(playing)
        self.guard.opened()

    def stop_tiles(self):
        """Stops every tile, giving back their memory; reload() starts them again."""
        self.set_playing(False)
        self.pending_loads.clear()
        self.seeking = False
        self.loaded_info = None
        for player in self.players:
            send(player, "stop")

    def reload(self, fraction, grid=None):
        """Loads the current video again at fraction of its parts, in grid if given, and plays."""
        if self.current is None:
            return
        if grid is not None:
            self.set_grid(*grid, check=False, reload=False)
        self.load(self.current.data(Qt.UserRole), fraction, True)

    def grid_box(self, rows, cols):
        """The largest a tile of a rows × cols grid shows its video at, in pixels: its
        share of the screen (the window can grow to it)."""
        screen = self.screen()
        size = screen.size() * screen.devicePixelRatio()
        return size.width() // cols, size.height() // rows

    def tile_box(self, n):
        """The largest the tile n shows its video at: in the grid, its share of the
        screen; enlarged, the whole screen."""
        if self.mosaic.zoomed == n:
            return self.grid_box(1, 1)
        return self.grid_box(self.rows, self.cols)

    def on_second(self, n):
        """Whether tile n decodes on the second decoder."""
        return n >= self.parts - self.second_tiles

    def wanted_size(self, n):
        info = self.loaded_info
        if info is None or not self.resizing or self.on_second(n):
            return None
        return decode_size(info.width, info.height, *self.tile_box(n))

    def open_in_tile(self, n, path, target):
        size = self.wanted_size(n)
        self.decoded_sizes[n] = size
        # For this file only; %length% quotes values holding commas or equal signs.
        options = {
            "start": f"{target:.3f}",
            # vaapi-copy: the second decoder's frames can't reach the NVIDIA card otherwise.
            "hwdec": "vaapi-copy" if self.on_second(n) else HWDEC if size is None else RESIZING_HWDEC,
            "vd-lavc-o": "" if size is None else f"resize={size[0]}x{size[1]}",
        }
        quoted = ",".join(f"{key}=%{len(value)}%{value}" for key, value in options.items())
        send(self.players[n], "set", "speed", "1")
        send(self.players[n], "loadfile", path, "replace", -1, quoted)

    def redecode(self, n):
        """Decodes tile n again at the size it now needs (enlarged or back in the grid),
        from where it is. Only for a tile decoded smaller than its video: the others are
        already at full size."""
        if n is None or n >= self.parts or self.decoded_sizes[n] is None:
            return
        size = self.wanted_size(n)
        info = self.loaded_info
        size = size or (info.width - info.width % 2, info.height - info.height % 2)
        if size == self.decoded_sizes[n]:
            return
        self.decoded_sizes[n] = size
        send(self.players[n], "set", "vd-lavc-o", f"resize={size[0]}x{size[1]}")
        send(self.players[n], "video-reload")

    def tile_ready(self, n):
        if n in self.pending_loads:
            self.open_in_tile(n, *self.pending_loads.pop(n))

    def show_nothing(self):
        self.pending_loads.clear()
        for player in self.players:
            send(player, "stop")
        self.current = None
        self.loaded_info = None
        self.second_tiles = 0
        self.chunk = 0.0
        self.seeking = False
        self.unzoom_without_seeking()
        for slider in self.grid_sliders:
            slider.setRange(0, 0)
        self.slider.set_own(None)
        for n in range(len(self.mosaic.tiles)):
            self.mosaic.set_clock(n, "")
        self.time_label.setText("Add videos to the playlist")
        self.setWindowTitle("Mosaic")
        self.set_playing(False)
        self.context.video_changed.emit("")

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        self.add_videos(expand(paths))

    @property
    def drops(self):
        """Each tile's frames dropped so far."""
        return [a + b for a, b in self.drop_counts]

    def position(self):
        """The grid's time: how far into its own part the first tile is. While a tile
        is enlarged, where the grid would be had it gone on playing."""
        if self.mosaic.zoomed is not None:
            now = time.monotonic()
            if self.playing and self.chunk > 0:
                self.grid_time = (self.grid_time + now - self.grid_clock) % self.chunk
            self.grid_clock = now
            return self.grid_time
        pos = self.times[0]
        return 0.0 if pos is None else pos - self.offsets[0]

    def zoomed_position(self):
        n = self.mosaic.zoomed
        pos = self.times[n]
        return 0.0 if pos is None else pos - self.offsets[n]

    def set_playing(self, playing):
        """Plays or pauses the grid, or only the zoomed tile while one is zoomed."""
        if self.mosaic.zoomed is not None:
            self.position()  # the grid's time up to now, before it stops or starts
        if playing and not self.playing:
            self.guard.quiet()
        self.playing = playing
        zoomed = self.mosaic.zoomed
        for n, player in enumerate(self.active):
            active = zoomed is None or n == zoomed
            pause = not (playing and active) or self.seeking
            send(player, "set", "pause", "yes" if pause else "no")
            if pause:
                send(player, "set", "speed", "1")
        icon = QStyle.SP_MediaPause if playing else QStyle.SP_MediaPlay
        self.play_button.setIcon(self.style().standardIcon(icon))

    def toggle_play(self):
        if self.current is not None:
            self.set_playing(not self.playing)

    def start_seeking(self, targets):
        self.guard.quiet()
        self.seeking = True
        self.seek_targets = list(targets)
        self.seek_started = time.monotonic()

    def seek_all(self, t, exact=True):
        if self.current is None:
            return
        t = min(max(t, 0.0), self.chunk)
        flags = "absolute+exact" if exact else "absolute+keyframes"
        self.start_seeking(offset + t for offset in self.offsets)
        for player, target in zip(self.active, self.seek_targets):
            send(player, "set", "pause", "yes")
            send(player, "set", "speed", "1")
            send(player, "seek", f"{target:.3f}", flags)

    def seek_zoomed(self, t, exact=True):
        n = self.mosaic.zoomed
        t = min(max(t, 0.0), self.chunk)
        self.zoom_seek = (n, t, time.monotonic())
        flags = "absolute+exact" if exact else "absolute+keyframes"
        send(self.players[n], "seek", f"{self.offsets[n] + t:.3f}", flags)

    def resume_after_seek(self):
        """Starts the tiles again together, once every one has landed where it was sent.
        The seeks are sent without waiting, so a tile that hasn't started its seek yet
        reports its old time: that's why the time is compared with the target."""
        if any(slider.isSliderDown() for slider in self.grid_sliders):
            return
        if time.monotonic() - self.seek_started < SEEK_TIMEOUT:
            waiting = False
            for player, pos, seeking, target in zip(
                self.active, self.times, self.tile_seeking, self.seek_targets
            ):
                if seeking or pos is None:
                    waiting = True
                elif abs(pos - target) > SEEK_LANDED:
                    waiting = True
                    # A tile opening a file can start at the keyframe before its
                    # start time instead of on it: send it there.
                    if time.monotonic() - self.seek_started > 1.0:
                        send(player, "seek", f"{target:.3f}", "absolute+exact")
            if waiting:
                return
        self.seeking = False
        self.set_playing(self.playing)

    def tick(self):
        if self.current is None or self.closing:
            return
        if self.seeking:
            self.resume_after_seek()
        for i in range(self.parts):  # each tile's time in the video, at its top right
            at = self.times[i]
            self.mosaic.set_clock(i, "" if at is None else clock(at))
        n = self.mosaic.zoomed
        if n is not None:
            t = self.zoomed_position()
            ended = self.tile_ended[n] and not self.tile_seeking[n]
            if self.playing and (t >= self.chunk - 0.05 or ended):
                # The part goes on in the next one (after the last, the first).
                self.zoom_neighbour(1 if n < self.parts - 1 else -n)
                return
            if not self.zoom_slider.isSliderDown():
                self.zoom_slider.setValue(int(t * 1000))
            self.zoom_time_label.setText(
                f"{clock(self.offsets[n] + t)} in the video    {clock(t)} / {clock(self.chunk)}"
            )
            self.update_edge_buttons(t)
        self.context.ticked.emit()
        if self.preview.isVisible() and (self.playing or n is None):
            self.preview.hide()
        t = self.position()
        if n is None and self.playing and not self.seeking and t >= self.chunk - 0.05:
            if self.playlist.count() > (1 if self.in_playlist(self.current) else 0):
                self.play_next()
                return
            self.seek_all(0.0)  # loop: every tile goes back to the start of its part
            t = 0.0
        if not any(slider.isSliderDown() for slider in self.grid_sliders):
            for slider in self.grid_sliders:
                slider.setValue(int(t * 1000))
        # The enlarged tile's own handle follows it; the others show the grid's time.
        self.slider.set_own(n, int(self.zoomed_position() * 1000) if n is not None else 0)
        if self.seeking and time.monotonic() - self.seek_started > 0.5:
            self.time_label.setText("Starting the tiles…")
            return
        self.time_label.setText(f"{clock(t)} / {clock(self.chunk)}")

    def correct_drift(self):
        """Keeps every tile at the first tile's time, offset by its part's start."""
        if not self.playing or self.seeking or self.mosaic.zoomed is not None:
            return
        if self.current is None or self.closing:
            return
        t = self.position()
        for player, offset, pos in zip(self.active[1:], self.offsets[1:], self.times[1:]):
            if pos is None:
                continue
            drift = (pos - offset) - t
            if abs(drift) > DRIFT_RESEEK:
                send(player, "set", "speed", "1")
                send(player, "seek", f"{offset + t:.3f}", "absolute+exact")
            elif abs(drift) > DRIFT_NUDGE:
                send(player, "set", "speed", f"{1.0 - max(-0.1, min(0.1, drift)):.3f}")
            else:
                send(player, "set", "speed", "1")

    def set_volume(self, volume, unmute=True):
        self.volume = min(max(int(volume), 0), 100)
        for player in self.players:
            send(player, "set", "volume", str(self.volume))
        self.volume_slider.blockSignals(True)
        self.volume_slider.setValue(self.volume)
        self.volume_slider.blockSignals(False)
        self.volume_label.setText(f"{self.volume}%")
        if unmute and self.muted and self.volume > 0:
            self.toggle_mute()  # changing the volume unmutes, as in most players
        else:
            self.apply_sound()

    def toggle_mute(self):
        self.muted = not self.muted
        self.apply_sound()

    def apply_sound(self):
        """Only the zoomed tile is heard: all the soundtracks at once would be noise."""
        zoomed = self.mosaic.zoomed
        for n, player in enumerate(self.players):
            audible = n == zoomed and not self.muted
            send(player, "set", "mute", "no" if audible else "yes")
        icon = QStyle.SP_MediaVolumeMuted if self.muted else QStyle.SP_MediaVolume
        self.mute_button.setIcon(self.style().standardIcon(icon))
        self.mute_button.setToolTip("Unmute (M)" if self.muted else "Mute (M)")

    def zoom(self, n):
        """Zooms tile n, pausing the others, or goes back to the grid when n is None:
        the tile shrinks to its place, and the grid goes on from its own time, which
        kept going while the zoomed tile played."""
        old = self.mosaic.zoomed
        if n == old or self.current is None:
            return
        self.grid_time = self.position()  # from the grid, or the grid's clock while zoomed
        self.grid_clock = time.monotonic()
        if n is None or old is None:
            self.mosaic.zoom_animated(n)  # from the grid, or back to it
        else:
            self.mosaic.zoomed = n  # from one part to another: at once
            self.mosaic.relayout()
        self.zoom_bar.setVisible(n is not None)
        for slider in self.grid_sliders:
            slider.setEnabled(n is None)
        self.apply_sound()
        self.redecode(old)
        self.redecode(n)
        if n is None:
            self.seek_all(self.grid_time)  # brings the zoomed tile back in step
            return
        self.align_zoom_bar()
        self.zoom_title.setText(f"Part {n + 1}")
        self.set_playing(self.playing)

    def update_edge_buttons(self, t):
        """Near the end of the zoomed part, offers the next part; near its start, the
        previous one."""
        n = self.mosaic.zoomed
        edge = min(EDGE_TIME, self.chunk / 5)
        before = after = None
        if n > 0 and t < edge:
            before = f"◀  Part {n}\nfrom {clock(self.offsets[n - 1])}"
        if n < self.parts - 1 and t > self.chunk - edge:
            after = f"Part {n + 2}  ▶\nfrom {clock(self.offsets[n + 1])}"
        self.mosaic.show_edge_buttons(before, after)

    def step_zoomed(self, at, step):
        """An arrow on the enlarged tile, at `at` into its part: seeks by step. Already
        at the start of the part (or its end), it goes on in the previous (or next) part,
        as if the parts were one video."""
        n = self.mosaic.zoomed
        if step < 0 and at <= AT_EDGE and n > 0:
            self.zoom(n - 1)
            at += self.chunk
        elif step > 0 and at >= self.chunk - AT_EDGE and n < self.parts - 1:
            self.zoom(n + 1)
            at -= self.chunk
        target = min(max(at + step, 0.0), self.chunk)
        self.seek_zoomed(target)
        self.update_edge_buttons(target)

    def zoom_neighbour(self, step):
        """Enlarges the part after (or before) the zoomed one, from its start."""
        n = self.mosaic.zoomed
        if n is None or not 0 <= n + step < self.parts:
            return
        self.zoom(n + step)
        self.seek_zoomed(0.0)
        self.update_edge_buttons(0.0)

    def unzoom_without_seeking(self):
        """Back to the grid when another video is about to load anyway."""
        self.mosaic.zoomed = None
        self.mosaic.relayout()
        self.zoom_bar.hide()
        for slider in self.grid_sliders:
            slider.setEnabled(True)
        self.apply_sound()

    def tile_clicked(self, n):
        self.zoom(None if self.mosaic.zoomed is not None else n)

    def go_to(self, seconds):
        """Enlarges the part holding this time of the video, and seeks there."""
        if self.current is None or not self.chunk:
            return
        n = min(max(int(seconds // self.chunk), 0), self.parts - 1)
        self.zoom(n)
        self.seek_zoomed(seconds - self.offsets[n])

    def preview_at(self, ms):
        """Shows the frame under the mouse on the enlarged tile's bar, while paused."""
        n = self.mosaic.zoomed
        if ms < 0 or n is None or self.playing or self.current is None:
            self.preview.hide()
            return
        t = self.offsets[n] + ms / 1000
        self.preview.t = round(t, 1)
        self.preview.time.setText(f"{clock_precise(t)} in the video    {clock_precise(ms / 1000)} in the part")
        self.preview.adjustSize()
        x = self.zoom_slider.mapTo(self.centralWidget(), QPoint(self.zoom_slider.value_x(ms), 0)).x()
        x = min(max(x - self.preview.width() // 2, 4), self.centralWidget().width() - self.preview.width() - 4)
        self.preview.move(x, self.zoom_bar.y() - self.preview.height() - 4)
        self.preview.show()
        self.preview.raise_()
        self.thumbnailer.request(self.current.data(Qt.UserRole), t)

    def show_thumbnail(self, path, t, frame):
        # A frame on its way while the mouse moved on is still closer than none.
        if self.preview.isVisible() and self.current is not None and path == self.current.data(Qt.UserRole):
            self.preview.set_frame(frame)

    def eventFilter(self, obj, event):
        """Handles the shortcuts before any control can take them: Space must play
        and pause whatever was clicked last."""
        if event.type() == QEvent.MouseButtonPress and isinstance(obj, QWidget) and obj.window() is self:
            self.drop_text_focus(obj)
            view = obj if isinstance(obj, QAbstractItemView) else obj.parentWidget()
            if isinstance(view, QAbstractItemView) and not isinstance(view, QHeaderView):
                self.last_list = view  # a list's clicks land on its viewport
        if event.type() == QEvent.KeyPress and isinstance(obj, QWidget) and obj.window() is self:
            key = event.key()
            focus = QApplication.focusWidget()
            in_text = isinstance(focus, (QLineEdit, QAbstractSpinBox)) and focus.window() is self
            if in_text:
                used = self.context.handle_field_key(obj, focus, event)
                if used is not None:
                    return used
                if self.arrow_past_edge(focus, event):
                    self.handle_key(key, event.modifiers())
                    return True
            if key == Qt.Key_Shift:
                return super().eventFilter(obj, event)
            if in_text:
                # Typing in a text field: the keys are text, Esc goes back to the video.
                if key == Qt.Key_Escape:
                    focus.clearFocus()
                    return True
                if key in (Qt.Key_Return, Qt.Key_Enter):
                    QTimer.singleShot(0, focus.clearFocus)  # after it takes what was typed
                return False
            if self.handle_key(key, event.modifiers()):
                return True
        return super().eventFilter(obj, event)

    @staticmethod
    def arrow_past_edge(field, event):
        """← with the cursor already at the start of a field (→ at its end), in a field
        with the Qt property arrowsSeekAtEdges: the arrow seeks, as outside the field."""
        if not isinstance(field, QLineEdit) or not field.property("arrowsSeekAtEdges"):
            return False
        if field.hasSelectedText() or event.modifiers() & ~(Qt.ShiftModifier | Qt.KeypadModifier):
            return False
        if event.key() == Qt.Key_Left:
            return field.cursorPosition() == 0
        if event.key() == Qt.Key_Right:
            return field.cursorPosition() == len(field.text())
        return False

    def drop_text_focus(self, clicked):
        """A click outside the text field being typed in (on a tile, a bar, a button)
        gives the keys back to the player. Widgets with the keepsTextFocus property (such
        as a list of suggestions for the field) leave the typing going."""
        focus = QApplication.focusWidget()
        if not isinstance(focus, (QLineEdit, QSpinBox)) or focus.window() is not self:
            return
        if clicked is focus or focus.isAncestorOf(clicked):
            return
        widget = clicked
        while widget is not None:
            if widget.property("keepsTextFocus"):
                return
            widget = widget.parentWidget()
        focus.clearFocus()

    def handle_key(self, key, modifiers=Qt.NoModifier):
        if self.closing:
            return True
        if modifiers & Qt.AltModifier:
            return False  # Alt+F and the like open the menus
        if self.context.handle_key(key, modifiers):
            return True
        if key in (Qt.Key_Space, Qt.Key_MediaTogglePlayPause, Qt.Key_MediaPlay, Qt.Key_MediaPause):
            self.toggle_play()
        elif key == Qt.Key_Escape:
            if self.mosaic.zoomed is not None:
                self.zoom(None)
            elif self.isFullScreen():
                self.showNormal()
        elif key in (Qt.Key_F, Qt.Key_F11):
            self.toggle_full_screen()
        elif key in (Qt.Key_Left, Qt.Key_Right):
            step = FINE_STEP if modifiers & Qt.ShiftModifier else SEEK_STEP
            step = step if key == Qt.Key_Right else -step
            # From where the last seek is going, so quick presses add up before it lands.
            n = self.mosaic.zoomed
            if n is not None:
                seek_n, seek_t, when = self.zoom_seek
                recent = seek_n == n and time.monotonic() - when < 0.6
                self.step_zoomed(seek_t if recent else self.zoomed_position(), step)
            elif self.seeking and self.seek_targets:
                self.seek_all(self.seek_targets[0] - self.offsets[0] + step)
            else:
                self.seek_all(self.position() + step)
        elif key in (Qt.Key_Up, Qt.Key_VolumeUp):
            self.set_volume(self.volume + VOLUME_STEP)
        elif key in (Qt.Key_Down, Qt.Key_VolumeDown):
            self.set_volume(self.volume - VOLUME_STEP)
        elif key in (Qt.Key_M, Qt.Key_VolumeMute):
            self.toggle_mute()
        elif key in (Qt.Key_N, Qt.Key_MediaNext):
            self.play_next()
        elif key in (Qt.Key_P, Qt.Key_MediaPrevious):
            self.play_previous()
        elif key == Qt.Key_L:
            self.toggle_playlist()
        elif key == Qt.Key_Delete and self.last_list in (None, self.playlist):
            if modifiers & Qt.ControlModifier:
                self.move_to_deleted()  # files to delete later, with the red button
            else:
                self.remove_selected()  # out of the playlist only
        elif key == Qt.Key_Delete and self.last_list is self.deleted:
            self.restore_selected()
        elif key in PRESETS:
            self.set_grid(*PRESETS[key])
        elif key == Qt.Key_Q:
            self.close()
        else:
            return False
        return True

    def closeEvent(self, event):
        self.closing = True
        self.settings.setValue("volume", self.volume)
        self.settings.setValue("muted", self.muted)
        self.settings.setValue("last_folder", self.last_folder)
        self.settings.setValue("grid", f"{self.rows}x{self.cols}")
        self.save_dock_layout()
        self.save_window_size()
        self.settings.sync()
        for info in self.plugin_infos:
            if info.plugin is not None:
                try:
                    info.plugin.shutdown()
                except Exception as error:  # noqa: BLE001 — a plugin bug never blocks quitting
                    print(f"mosaic: plugin {info.name}: shutdown failed: {error}", file=sys.stderr)
        self.timer.stop()
        self.drift_timer.stop()
        self.guard.timer.stop()
        # The tiles' frame callbacks stay: replacing one frees it, which crashes when
        # mpv's video thread is calling it. The process ends before the tiles go.
        for player in self.players:
            send(player, "stop")  # silences the window's sound at once
        super().closeEvent(event)
