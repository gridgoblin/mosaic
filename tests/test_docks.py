"""The panels (playlist, plugins' docks) move between the sides and come back there."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDockWidget


def test_panels_can_move_to_either_side_and_are_remembered(player):
    dock = player.playlist_dock
    assert dock.features() & QDockWidget.DockWidgetMovable
    assert not dock.features() & QDockWidget.DockWidgetFloatable
    assert dock.isAreaAllowed(Qt.LeftDockWidgetArea) and not dock.isAreaAllowed(Qt.TopDockWidgetArea)
    shown = dock.isVisible()
    try:
        player.addDockWidget(Qt.LeftDockWidgetArea, dock)
        player.save_dock_layout()
        player.addDockWidget(Qt.RightDockWidgetArea, dock)
        dock.setVisible(not shown)
        player.restore_dock_layout()
        assert player.dockWidgetArea(dock) == Qt.LeftDockWidgetArea
        assert dock.isVisible() != shown  # showing or not stays the owner's choice
    finally:
        player.addDockWidget(Qt.RightDockWidgetArea, dock)
        dock.setVisible(shown)
        player.settings.remove("dock_layout")


def test_plugin_docks_can_move_too(player):
    for dock in player.findChildren(QDockWidget):
        assert dock.objectName(), dock.windowTitle()
        assert dock.features() & QDockWidget.DockWidgetMovable, dock.windowTitle()
