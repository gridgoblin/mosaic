"""The example in PLUGINS.md works as written."""

import re
import tomllib
import types
from pathlib import Path

import pytest
from PySide6.QtCore import Qt

from mosaic.plugins import loader
from mosaic.testing import landed, press

GUIDE = (Path(__file__).parent.parent / "PLUGINS.md").read_text(encoding="utf-8")


def block(language, containing):
    (found,) = [b for b in re.findall(rf"```{language}\n(.*?)```", GUIDE, re.S) if containing in b]
    return found


def test_the_example_pyproject_registers_the_plugin():
    project = tomllib.loads(block("toml", "mosaic-bookmarks"))
    points = project["project"]["entry-points"]["mosaic.plugins"]
    assert points == {"bookmarks": "mosaic_bookmarks:BookmarksPlugin"}
    assert not any(d.startswith("PySide6") for d in project["project"]["dependencies"])


@pytest.fixture
def bookmarks(player):
    """The example started in the test window, and taken away afterwards."""
    module = types.ModuleType("mosaic_bookmarks")
    exec(compile(block("python", "class BookmarksPlugin"), "PLUGINS.md", "exec"), module.__dict__)
    context = player.context
    keys = list(context._key_handlers)
    info = loader.PluginInfo("bookmarks", "mosaic-bookmarks", "0.1.0")
    plugin = loader.start(module.BookmarksPlugin, info, context)
    assert info.status == "loaded"
    yield plugin
    plugin.shutdown()
    context._key_handlers[:] = keys
    context.video_changed.disconnect(plugin.show_bookmarks)
    player.view_menu.removeAction(plugin.dock.toggleViewAction())
    player.removeDockWidget(plugin.dock)
    plugin.dock.deleteLater()


@pytest.mark.gui
def test_the_example_plugin(player, bookmarks):
    player.zoom(3)
    player.seek_zoomed(2.0)
    landed(player)
    press(Qt.Key_B)
    assert bookmarks.list.count() == 1 and bookmarks.list.item(0).text() == "00:32.0"
    assert bookmarks.dock.isVisible()
    player.zoom(None)
    landed(player)
    bookmarks.list.itemDoubleClicked.emit(bookmarks.list.item(0))
    landed(player)
    assert player.mosaic.zoomed == 3 and player.zoomed_position() == pytest.approx(2.0, abs=0.1)
    press(Qt.Key_B, Qt.ControlModifier)  # with Ctrl: not the plugin's
    assert bookmarks.list.count() == 1
    bookmarks.shutdown()
    saved = bookmarks.settings.value("bookmarks")
    assert '"' + player.context.current_video() + '": [32.0]' in saved
