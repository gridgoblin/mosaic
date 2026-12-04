import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QDockWidget, QLineEdit

from mosaic.plugins import API_VERSION, Plugin, loader
from mosaic.testing import enter, landed, press, type_text, wait, wait_until


class Recorder(Plugin):
    def setup(self, context):
        context.seen = getattr(context, "seen", []) + [type(self).__name__]


class Broken(Plugin):
    def setup(self, context):
        raise RuntimeError("boom")


class TooNew(Plugin):
    api_version = API_VERSION + 1


class Context:
    """Enough of a context for plugins that only record they started."""


def test_a_broken_or_incompatible_plugin_is_skipped_not_fatal(capsys):
    context = Context()
    infos = loader.load(context, classes={"recorder": Recorder, "broken": Broken, "too_new": TooNew})
    status = {info.name: info.status for info in infos}
    assert status["recorder"] == "loaded"
    assert status["broken"] == "failed: boom"
    assert status["too_new"].startswith(f"written for plugin API {API_VERSION + 1}")
    assert context.seen == ["Recorder"]
    assert "plugin broken: failed: boom" in capsys.readouterr().err


class FakeEntryPoint:
    def __init__(self, name, cls, fails=False):
        self.name, self.cls, self.fails, self.dist = name, cls, fails, None

    def load(self):
        if self.fails:
            raise ImportError("no module named nowhere")
        return self.cls


def test_installed_plugins_load_unless_disabled(monkeypatch):
    points = [FakeEntryPoint("b_recorder", Recorder), FakeEntryPoint("a_off", Recorder),
              FakeEntryPoint("c_missing", None, fails=True)]  # fmt: skip
    monkeypatch.setattr(loader, "entry_points", lambda group: points if group == loader.GROUP else [])
    context = Context()
    infos = loader.load(context, disabled=["a_off"])
    assert [(info.name, info.status) for info in infos] == [
        ("a_off", "disabled"),
        ("b_recorder", "loaded"),
        ("c_missing", "failed: no module named nowhere"),
    ]
    assert context.seen == ["Recorder"]


def test_mosaic_itself_brings_no_plugin():
    packages = {info.package for _, info in loader.discover()}
    assert "mosaic" not in packages


# The API, on the real window


def make_dock(widget):
    dock = QDockWidget("Test")
    dock.setObjectName("test dock")
    dock.setWidget(widget)
    return dock


@pytest.fixture
def handlers(player):
    """Registers handlers for one test, and takes them away afterwards."""
    context = player.context
    keys, fields = list(context._key_handlers), list(context._field_key_handlers)
    yield context
    context._key_handlers[:] = keys
    context._field_key_handlers[:] = fields


@pytest.mark.gui
def test_key_handlers_come_before_the_players_shortcuts(player, handlers):
    pressed = []
    handlers.add_key_handler(lambda key, mods: pressed.append(key) or key == Qt.Key_M)
    muted = player.muted
    press(Qt.Key_M)  # used by the plugin: the player doesn't mute
    assert pressed == [Qt.Key_M] and player.muted == muted
    press(Qt.Key_Space)  # not used: the player plays
    assert player.playing


@pytest.mark.gui
def test_field_key_handlers_see_keys_typed_in_fields(player, handlers):
    field = QLineEdit()
    player.add_plugin_dock(make_dock(field), "")
    seen = []

    def handler(receiver, focus, event):
        if receiver is focus:
            seen.append(event.text())
        return True if event.key() == Qt.Key_X else None

    handlers._field_key_handlers.insert(0, handler)  # before any other plugin's
    try:
        field.setFocus()
        wait_until(field.hasFocus, 2, "the field has no focus")
        type_text("axb")
        assert field.text() == "ab"  # x used by the handler
        assert seen == ["a", "x", "b"]
    finally:
        dock = field.parentWidget()
        player.view_menu.removeAction(dock.toggleViewAction())
        player.removeDockWidget(dock)
        dock.deleteLater()


@pytest.mark.gui
def test_video_changed_and_ticked_signals(player):
    changes, ticks = [], []
    player.context.video_changed.connect(changes.append)
    player.context.ticked.connect(lambda: ticks.append(1))
    try:
        player.open_item(player.playlist.item(0))
        assert changes == [player.playlist.item(0).data(Qt.UserRole)]
        wait_until(lambda: len(ticks) >= 3, 2, "no ticks")
    finally:
        player.context.video_changed.disconnect(changes.append)


@pytest.mark.gui
def test_state_seen_by_plugins(player):
    context = player.context
    assert context.current_video() == player.playlist.item(0).data(Qt.UserRole)
    assert context.parts() == 16 and context.tile_count() >= 16
    assert context.part_length() == pytest.approx(10.0, abs=0.05)
    assert context.part_start(3) == pytest.approx(30.0, abs=0.2)
    assert context.zoomed_tile() is None
    enter(player.mosaic.tiles[5])
    assert context.hovered_tile() == 5
    player.zoom(2)
    assert context.zoomed_tile() == 2


@pytest.mark.gui
def test_tile_captions(player):
    tile = player.mosaic.tiles[1]
    player.context.set_tile_caption(1, "<b>hello</b>")
    assert tile.caption.isVisible() and tile.caption.text() == "<b>hello</b>"
    assert tile.caption.geometry().left() == tile.geometry().left() + 4
    player.context.set_tile_caption(1, "")
    assert not tile.caption.isVisible()


@pytest.mark.gui
def test_services_between_plugins(player):
    context = player.context
    store = object()
    context.provide("test store", store)
    assert context.service("test store") is store
    assert context.service("nothing") is None


def test_plugins_import_only_from_mosaic_plugins():
    import mosaic.plugins as api

    assert set(api.__all__) == {"API_VERSION", "Plugin", "PluginContext", "clock", "clock_precise", "expand",
                                "is_video", "natural_key", "oshash", "parse_clock"}  # fmt: skip
    assert api.clock_precise(api.parse_clock("1:23.4")) == "01:23.4"


def test_plugins_add_and_play_videos(player, video, tmp_path):
    import shutil

    context = player.context
    other = str(tmp_path / "other.mp4")
    shutil.copy(video, other)
    try:
        context.add_videos([video, other])  # the one already there isn't added twice
        assert [player.playlist.item(i).data(Qt.UserRole) for i in range(player.playlist.count())] == [video, other]
        assert context.current_video() == video  # something was playing: it goes on
        context.play_video(other)
        wait_until(lambda: context.current_video() == other and not player.seeking, 30, "other didn't play")
        context.play_video(video)
        wait_until(lambda: context.current_video() == video and not player.seeking, 30, "video didn't play")
        assert player.playlist.count() == 2
    finally:
        for i in reversed(range(player.playlist.count())):
            if player.playlist.item(i).data(Qt.UserRole) == other:
                player.playlist.takeItem(i)


def test_the_helpers_find_videos_as_mosaic_does(tmp_path):
    from mosaic.plugins import expand, is_video, natural_key

    for name in ("Episode 10.mkv", "Episode 2.mp4", "notes.txt"):
        (tmp_path / name).write_bytes(b"")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "deeper.mkv").write_bytes(b"")
    assert [p.rsplit("/", 1)[1] for p in expand([str(tmp_path)])] == ["Episode 2.mp4", "Episode 10.mkv"]
    assert is_video("a.MKV") and not is_video("a.txt")
    assert sorted(["b10", "b9"], key=natural_key) == ["b9", "b10"]


@pytest.mark.gui
@pytest.mark.parametrize("seeks", [True, False])
def test_arrows_seek_from_the_edges_of_a_field_that_asks_for_it(player, seeks):
    field = QLineEdit()
    field.setProperty("arrowsSeekAtEdges", seeks)
    player.add_plugin_dock(make_dock(field), "")
    try:
        player.zoom(2)
        player.seek_zoomed(5.0)
        landed(player)
        wait(0.7)  # past the time quick presses add up
        field.setFocus()
        wait_until(field.hasFocus, 2, "the field has no focus")
        type_text("12")
        press(Qt.Key_Right)  # at the end already
        landed(player)
        assert player.zoomed_position() == pytest.approx(10.0 if seeks else 5.0, abs=0.1)
        assert field.hasFocus() and field.text() == "12"
        press(Qt.Key_Left)  # the cursor moves: no seek
        press(Qt.Key_Left)
        assert field.cursorPosition() == 0
        wait(0.7)
        landed(player)
        assert player.zoomed_position() == pytest.approx(10.0 if seeks else 5.0, abs=0.1)
        press(Qt.Key_Left)  # at the start already
        landed(player)
        assert player.zoomed_position() == pytest.approx(5.0, abs=0.1)
        assert field.hasFocus()
    finally:
        dock = field.parentWidget()
        player.view_menu.removeAction(dock.toggleViewAction())
        player.removeDockWidget(dock)
        dock.deleteLater()


@pytest.mark.gui
def test_plugins_tint_the_playlist(player):
    context = player.context
    item = player.playlist.item(0)
    tinted = set()
    context.add_playlist_style(lambda path: QColor("#335533") if path in tinted else None)
    try:
        assert item.background().style() == Qt.NoBrush
        tinted.add(item.data(Qt.UserRole))
        context.restyle_playlist()
        assert item.background().color() == QColor("#335533")
        tinted.clear()
        context.restyle_playlist()
        assert item.background().style() == Qt.NoBrush
    finally:
        context._playlist_styles.clear()
