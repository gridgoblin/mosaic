import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from mosaic.media import clock
from mosaic.testing import click, hover, landed, press, wait, wait_until

pytestmark = pytest.mark.gui


def drift(player):
    """How far the tiles are from the first one, within their parts."""
    times = [t - o for t, o in zip(player.times[: player.parts], player.offsets) if t is not None]
    return max(times) - min(times)


def test_every_tile_plays_its_part_in_sync(player):
    assert player.parts == 16 and player.chunk == pytest.approx(10.0, abs=0.05)
    press(Qt.Key_Space)
    assert player.playing
    wait(2)
    assert player.position() > 1.0
    assert drift(player) < 0.15
    for n in (0, 7, 15):
        assert player.times[n] - player.offsets[n] == pytest.approx(player.position(), abs=0.15)
    press(Qt.Key_Space)
    assert not player.playing


@pytest.mark.parametrize(
    "key, modifiers, expected",
    [(Qt.Key_Right, Qt.NoModifier, 10.0), (Qt.Key_Left, Qt.NoModifier, 0.0),
     (Qt.Key_Right, Qt.ShiftModifier, 5.5), (Qt.Key_Left, Qt.ShiftModifier, 4.5)],
)  # fmt: skip
def test_arrows_seek_the_enlarged_tile(player, key, modifiers, expected):
    """5 s, or half a second with Shift, from 5 s into the part."""
    player.zoom(2)
    player.seek_zoomed(5.0)
    landed(player)
    wait(0.7)  # past the time quick presses add up
    press(key, modifiers)
    landed(player)
    assert player.zoomed_position() == pytest.approx(expected, abs=0.1)


def test_quick_presses_add_up_before_the_seek_lands(player):
    player.zoom(2)
    landed(player)
    for _ in range(3):
        press(Qt.Key_Right, Qt.ShiftModifier)
    landed(player)
    assert player.zoomed_position() == pytest.approx(1.5, abs=0.1)


def test_arrows_go_on_in_the_neighbouring_parts(player):
    """At the start of a part, ← goes on near the end of the one before; at the end of
    a part, → goes on in the next. Not before the first part, nor after the last."""
    player.zoom(3)
    player.seek_zoomed(2.0)
    landed(player)
    wait(0.7)
    press(Qt.Key_Left)  # 2 s → the start of part 4, not further
    landed(player)
    assert player.mosaic.zoomed == 3 and player.zoomed_position() == pytest.approx(0.0, abs=0.1)
    press(Qt.Key_Left)  # quick: from where that seek went
    landed(player)
    assert player.mosaic.zoomed == 2
    assert player.zoomed_position() == pytest.approx(player.chunk - 5.0, abs=0.1)
    press(Qt.Key_Right)  # back to the end of part 3, then on into part 4
    press(Qt.Key_Right, Qt.ShiftModifier)
    landed(player)
    assert player.mosaic.zoomed == 3 and player.zoomed_position() == pytest.approx(0.5, abs=0.1)
    player.zoom(None)
    player.zoom(0)
    player.seek_zoomed(0.0)
    landed(player)
    wait(0.7)
    press(Qt.Key_Left)
    landed(player)
    assert player.mosaic.zoomed == 0 and player.zoomed_position() == pytest.approx(0.0, abs=0.1)


def test_arrows_seek_the_whole_grid_together(player):
    press(Qt.Key_Right)
    landed(player)
    press(Qt.Key_Right, Qt.ShiftModifier)
    landed(player)
    assert player.position() == pytest.approx(5.5, abs=0.1)
    assert drift(player) < 0.05
    press(Qt.Key_Left)
    press(Qt.Key_Left)  # below 0: stops at the start
    landed(player)
    assert player.position() == pytest.approx(0.0, abs=0.1)


def test_enlarging_a_tile_pauses_the_others_but_not_the_grids_time(player):
    player.set_playing(True)
    click(player.mosaic.tiles[5])
    assert player.mosaic.zoomed == 5 and player.zoom_bar.isVisible()
    wait(0.6)  # it grows from its place
    assert player.mosaic.tiles[5].width() > player.mosaic.width() * 0.9
    grid_time = player.position()
    other = player.times[2]
    wait(1)
    assert player.times[2] == pytest.approx(other, abs=0.05)  # the other tiles wait...
    assert player.position() == pytest.approx(grid_time + 1, abs=0.3)  # ...the grid's time goes on
    assert player.slider.value() == pytest.approx(player.position() * 1000, abs=300)
    assert player.zoomed_position() > 0.7  # the enlarged tile plays
    player.set_playing(False)
    paused_at = player.position()
    wait(0.5)
    assert player.position() == pytest.approx(paused_at, abs=0.02)  # paused: it waits
    press(Qt.Key_Escape)
    assert player.mosaic.zoomed is None and not player.zoom_bar.isVisible()
    landed(player)
    assert player.position() == pytest.approx(paused_at, abs=0.15)  # the tiles went there
    assert drift(player) < 0.15


def test_a_tile_grows_from_its_place_and_shrinks_back_to_it(player):
    mosaic = player.mosaic
    small = mosaic.tiles[5].geometry()
    player.zoom(5)
    wait(0.25)
    assert small.width() < mosaic.tiles[5].width() < mosaic.width() * 0.9  # growing
    wait(0.4)
    assert mosaic.tiles[5].width() > mosaic.width() * 0.9
    player.zoom_neighbour(2)  # now on part 8 (tile 7)
    place = mosaic.tiles[6].geometry()  # tile 7's neighbour, on the same row of the grid
    big = mosaic.tiles[7].geometry()
    press(Qt.Key_Escape)
    wait(0.25)
    middle = mosaic.tiles[7].geometry()
    assert place.width() < middle.width() < big.width()  # on its way
    wait(0.4)
    end, place = mosaic.tiles[7].geometry(), mosaic.tiles[6].geometry()
    assert abs(end.width() - place.width()) <= 1 and end.top() == place.top()
    assert abs(end.left() - place.right()) <= 4  # tile 8 back at its place, not tile 6
    landed(player)


def test_edge_buttons_open_the_neighbouring_parts(player):
    mosaic = player.mosaic
    player.zoom(5)
    player.seek_zoomed(1.0)
    landed(player)
    wait(0.2)
    assert mosaic.previous_button.isVisible() and not mosaic.next_button.isVisible()
    player.seek_zoomed(player.chunk - 1.0)
    landed(player)
    wait(0.2)
    assert mosaic.next_button.isVisible() and "Part 7" in mosaic.next_button.text()
    click(mosaic.next_button)
    landed(player)
    assert mosaic.zoomed == 6 and player.zoomed_position() < 0.5
    player.zoom(None)
    player.zoom(0)
    player.seek_zoomed(1.0)
    landed(player)
    wait(0.2)
    assert not mosaic.previous_button.isVisible()  # no part before the first


def test_the_end_of_an_enlarged_part_goes_on_in_the_next(player):
    player.zoom(4)
    player.set_playing(True)
    player.seek_zoomed(player.chunk - 0.8)
    wait_until(lambda: player.mosaic.zoomed == 5, 4, "still on part 5")
    assert player.zoomed_position() < 1.5


def test_after_the_last_part_comes_the_first(player):
    player.zoom(player.parts - 1)
    player.set_playing(True)
    player.seek_zoomed(player.chunk - 0.8)
    wait_until(lambda: player.mosaic.zoomed == 0, 5, "the last part didn't go back to the first")
    assert player.zoomed_position() < 2.0


def test_changing_the_grid_keeps_the_point_in_the_parts(player):
    player.seek_all(5.0)  # halfway through each part
    landed(player)
    player.set_grid(3, 5)
    landed(player)
    assert (player.parts, player.mosaic.rows, player.mosaic.cols) == (15, 3, 5)
    assert player.chunk == pytest.approx(160 / 15, abs=0.05)
    assert player.position() == pytest.approx(player.chunk / 2, abs=0.2)
    tile = player.mosaic.tiles[0]
    assert tile.width() > tile.height()  # 5 columns in a wide window


def test_the_time_bar_has_one_segment_and_handle_per_part(player):
    slider = player.slider
    assert slider.segments == player.parts == 16
    # The same spot in any segment is the same time in every part.
    for segment in (0, 9, 15):
        click(slider, QPoint(slider.value_x(3000, segment), slider.height() // 2))
        landed(player)
        assert player.position() == pytest.approx(3.0, abs=0.2)
        assert slider.segment_at(slider.value_x(3000, segment)) == segment
    # A drag stays in the segment it started in.
    start = QPoint(slider.value_x(2000, 4), slider.height() // 2)
    QTest.mousePress(slider, Qt.LeftButton, Qt.NoModifier, start)
    QTest.mouseMove(slider, QPoint(slider.value_x(8000, 4), start.y()))
    QTest.mouseMove(slider, QPoint(slider.value_x(5000, 6), start.y()))  # past its end
    QTest.mouseRelease(slider, Qt.LeftButton, Qt.NoModifier, QPoint(slider.value_x(5000, 6), start.y()))
    landed(player)
    assert slider.value() == player.part_slider.value() == slider.maximum()
    assert player.position() == pytest.approx(player.chunk, abs=0.3)
    # The segments touch, and the bar takes the window's width.
    for segment in range(slider.segments - 1):
        left, length = slider.track(segment)
        assert left + length == slider.track(segment + 1)[0]
    assert slider.width() >= player.centralWidget().width() - 20
    player.set_grid(3, 5)
    landed(player)
    assert slider.segments == 15


def test_the_part_bar_seeks_within_one_part(player):
    bar = player.part_slider
    assert bar.segments == 1 and bar.width() == player.slider.width()
    click(bar, QPoint(bar.value_x(6000), bar.height() // 2))
    landed(player)
    assert player.position() == pytest.approx(6.0, abs=0.2)
    assert player.slider.value() == pytest.approx(6000, abs=200)  # the parts' handles follow
    player.zoom(2)
    assert not bar.isEnabled() and not player.slider.isEnabled()


def picker_cell(picker, rows, cols):
    """The middle of the cell giving rows x cols."""
    return picker.cell_rect(rows - 1, cols - 1).center()


def test_the_grid_button_opens_a_picker(player):
    assert player.grid_button.text() == "4×4"
    player.grid_button.click()
    picker = player.grid_picker
    wait_until(picker.isVisible, 3, "no picker")
    assert picker.current == (4, 4)
    point = QPointF(picker_cell(picker, 2, 3))
    QApplication.sendEvent(picker, QMouseEvent(QEvent.MouseMove, point, picker.mapToGlobal(point),
                                               Qt.NoButton, Qt.NoButton, Qt.NoModifier))  # fmt: skip
    wait_until(lambda: picker.hover == (2, 3), 3, str(picker.hover))
    assert picker.caption() == "2 × 3 = 6 tiles"
    assert not picker.allowed(5, 6) and picker.allowed(5, 5) and picker.allowed(6, 4)  # 25 at most
    QTest.mouseClick(picker, Qt.LeftButton, pos=picker_cell(picker, 5, 6))
    assert picker.isVisible() and (player.rows, player.cols) == (4, 4)  # 30: not taken
    QTest.mouseClick(picker, Qt.LeftButton, pos=picker_cell(picker, 2, 3))
    wait_until(lambda: not picker.isVisible(), 3, "still open")
    assert (player.rows, player.cols) == (2, 3) and player.grid_button.text() == "2×3"


def test_the_grid_picker_with_the_keys(player):
    player.grid_button.click()
    picker = player.grid_picker
    wait_until(picker.isVisible, 3, "no picker")
    for key in (Qt.Key_Right, Qt.Key_Down, Qt.Key_Return):
        QTest.keyClick(picker, key)
    wait_until(lambda: not picker.isVisible(), 3, "still open")
    assert (player.rows, player.cols) == (5, 5)
    player.grid_button.click()
    wait_until(picker.isVisible, 3, "no picker")
    QTest.keyClick(picker, Qt.Key_Escape)
    wait_until(lambda: not picker.isVisible(), 3, "still open")
    assert (player.rows, player.cols) == (5, 5)


def test_number_keys_choose_square_grids(player):
    press(Qt.Key_3)
    assert (player.rows, player.cols) == (3, 3)
    press(Qt.Key_5)
    assert (player.rows, player.cols) == (5, 5)


def test_hovering_the_paused_time_bar_shows_the_frame(player):
    player.zoom(3)
    landed(player)
    slider = player.zoom_slider
    hover(slider, QPoint(slider.value_x(7300), slider.height() // 2))
    preview = player.preview
    assert preview.isVisible()
    assert preview.t == pytest.approx(37.3, abs=0.05)
    assert preview.time.text().startswith("00:37.3 in the video")
    wait_until(lambda: preview.image.pixmap() is not None and not preview.image.pixmap().isNull(), 5, "no frame")
    player.set_playing(True)
    wait(0.3)
    assert not preview.isVisible()  # only while paused


def test_full_screen_hides_the_menu_bar(player):
    press(Qt.Key_F)
    wait_until(player.isFullScreen, 3, "not full screen")
    wait(0.2)
    assert not player.menuBar().isVisible()
    press(Qt.Key_Escape)
    wait_until(lambda: not player.isFullScreen(), 3, "still full screen")
    assert player.menuBar().isVisible()


def test_alt_keys_are_left_to_the_menus(player):
    press(Qt.Key_F, Qt.AltModifier)
    wait(0.3)
    assert not player.isFullScreen()
    QApplication.activePopupWidget() and QApplication.activePopupWidget().close()


def test_the_menus(player):
    titles = [action.text() for action in player.menuBar().actions()]
    assert titles == ["&File", "&View", "&Playback"]
    view = [action.text() for action in player.view_menu.actions() if action.text()]
    assert "Playlist\tL" in view
    file = player.menuBar().actions()[0].menu()
    assert any(action.text() == "Configuration…" for action in file.actions())



def test_each_tile_shows_its_time_at_its_top_right(player):
    player.seek_all(4.0)
    landed(player)
    wait(0.3)
    mosaic = player.mosaic
    for n in (0, 6):
        tile, label = mosaic.tiles[n], mosaic.tiles[n].clock
        assert label.isVisible() and label.text() == clock(n * player.chunk + 4.0)
        assert label.geometry().right() <= tile.geometry().right()
        assert label.y() < tile.y() + 10  # at the top: the bottom left is for captions
    player.zoom(6)
    wait(0.7)
    assert mosaic.tiles[6].clock.isVisible() and not mosaic.tiles[0].clock.isVisible()


def test_the_enlarged_tiles_handle_on_the_parts_bar_follows_it(player):
    player.zoom(3)
    player.seek_zoomed(7.0)  # elsewhere than the grid
    landed(player)
    wait(0.2)
    own = player.slider.own
    assert own is not None and own[0] == 3 and own[1] == pytest.approx(7000, abs=200)
    assert player.slider.value() == pytest.approx(player.position() * 1000, abs=200)  # the others
    x = player.slider.value_x(own[1], 3)
    assert player.slider.track(3)[0] + player.slider.track(3)[1] * 0.6 < x  # 7 s of 10: past the middle
    press(Qt.Key_Escape)
    wait(0.7)
    assert player.slider.own is None
