"""The panels (playlist, plugins' docks) move between the sides and come back there."""

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDockWidget

from mosaic.testing import wait_until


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


def test_toggling_a_panel_in_the_view_menu_keeps_the_menu_open(player):
    menu = player.view_menu
    action = player.playlist_dock.toggleViewAction()
    shown = player.playlist_dock.isVisible()
    menu.popup(player.mapToGlobal(QPoint(20, 20)))
    wait_until(menu.isVisible, 2, "the menu didn't open")
    try:
        QTest.mouseClick(menu, Qt.LeftButton, Qt.NoModifier, menu.actionGeometry(action).center())
        assert player.playlist_dock.isVisible() != shown and menu.isVisible()
        menu.setActiveAction(action)
        QTest.keyClick(menu, Qt.Key_Return)
        assert player.playlist_dock.isVisible() == shown and menu.isVisible()
        full_screen = next(a for a in menu.actions() if a.text().startswith("Full screen"))
        QTest.mouseClick(menu, Qt.LeftButton, Qt.NoModifier, menu.actionGeometry(full_screen).center())
        assert not menu.isVisible()  # not a checkbox: closes as usual
        player.showNormal()
    finally:
        menu.hide()
        player.playlist_dock.setVisible(shown)


def test_the_window_size_is_remembered(player):
    size = player.size()
    try:
        player.resize(1000, 700)
        wait_until(lambda: player.size().width() == 1000, 3, "not resized")
        player.save_window_size()
        player.resize(1200, 800)
        wait_until(lambda: player.size().width() == 1200, 3, "not resized")
        player.restore_window_size()
        wait_until(lambda: (player.width(), player.height()) == (1000, 700), 3, str(player.size()))
    finally:
        player.settings.remove("window_geometry")
        player.resize(size)
