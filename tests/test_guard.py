"""The guard asking for a smaller grid when the machine can't take it, with readings
of free memory made up by the tests (the real ones vary)."""

import pytest

from mosaic import resources
from mosaic.resources import fitting_grid, tile_cost, tiles_that_fit
from mosaic.testing import landed, wait, wait_until


@pytest.mark.parametrize(
    "tiles, grid, expected",
    [(25, (5, 5), (5, 5)), (15, (5, 5), (3, 5)), (7, (5, 5), (2, 3)), (6, (1, 2), (2, 3)),
     (1, (4, 4), (1, 1)), (0, (4, 4), None), (40, (3, 8), (3, 8)), (12, (3, 8), (2, 6))],
)  # fmt: skip
def test_the_grid_that_fits_keeps_the_shape(tiles, grid, expected):
    assert fitting_grid(tiles, *grid) == expected


def test_a_4k_tile_costs_about_four_1080p_ones_in_video_memory():
    hd, _ = tile_cost(1920, 1080)
    uhd, _ = tile_cost(3840, 2160)
    assert 280 < hd < 340 and 750 < uhd < 850


def test_what_fits():
    vram, _ = tile_cost(3840, 2160)
    # 7000 MiB free: 8 tiles of 4K, far from 25.
    assert tiles_that_fit(3840, 2160, 7000, 20000) == int((7000 - resources.VIDEO_MEMORY_MARGIN) // vram)
    # What the tiles hold now comes back when they change video.
    assert tiles_that_fit(3840, 2160, 1000, 20000, held=(6000, 0)) == tiles_that_fit(3840, 2160, 7000, 20000)
    # Without memory of its own, the card's frames are in RAM.
    assert tiles_that_fit(1920, 1080, None, 6000) == int((6000 - resources.RAM_MARGIN) // sum(tile_cost(1920, 1080)))
    assert tiles_that_fit(1920, 1080, None, None) is None
    assert tiles_that_fit(1920, 1080, 100, 100) == 0


@pytest.fixture
def guard(player):
    """The guard on, with a little free video memory: at 640×360, the 16 tiles shown
    plus 500 MiB fit 15 tiles."""
    g = player.guard
    g.enabled = True
    g.timer.stop()  # the tests call watch() themselves
    g.free_video_memory = lambda: 500
    g.available_ram = lambda: 20000
    g.process_ram = lambda: 1000
    player.settings.remove("guard/kept")
    yield g
    g.close_question()
    g.enabled = False
    g.timer.start()
    g.free_video_memory = resources.free_video_memory
    g.available_ram = resources.available_ram
    g.process_ram = resources.process_ram
    player.settings.remove("guard/kept")


def test_a_grid_too_large_asks_for_one_that_fits(player, guard):
    player.set_grid(5, 5)
    assert guard.question is not None
    assert (player.rows, player.cols) == (4, 4)  # nothing changes before the answer
    assert "640×360" in guard.question.text() and "video memory" in guard.question.text()
    assert guard.question_buttons["use"].text() == "Use 3×5"
    guard.answer("use")
    landed(player)
    assert (player.rows, player.cols) == (3, 5)
    assert guard.question is None


def test_cancelling_keeps_the_grid(player, guard):
    player.set_grid(5, 5)
    guard.answer("cancel")
    assert (player.rows, player.cols) == (4, 4)
    assert (player.rows_box.value(), player.cols_box.value()) == (4, 4)


def test_keeping_a_grid_too_large_is_remembered(player, guard):
    player.set_grid(5, 5)
    guard.answer("keep")
    landed(player)
    assert (player.rows, player.cols) == (5, 5)
    assert not guard.watching  # going on regardless: not watched any more
    player.set_grid(4, 4)
    landed(player)
    player.set_grid(5, 5)  # the same size and parts: not asked again
    assert guard.question is None and (player.rows, player.cols) == (5, 5)


def test_opening_a_video_too_large_asks_first(player, guard):
    item = player.playlist.item(0)
    player.open_item(item, playing=False)
    assert guard.question is not None
    guard.answer("use")
    landed(player)
    assert (player.rows, player.cols) == (3, 5) and player.current is item


def test_running_out_of_ram_stops_the_tiles(player, guard):
    guard.opened()
    guard.available_ram = lambda: 100
    guard.process_ram = lambda: guard.ram_at_open + 3000
    player.set_playing(True)
    guard.watch()
    assert guard.question is not None and "RAM" in guard.question.text()
    assert not player.playing
    wait_until(lambda: all(t is None for t in player.times[: player.parts]), 5, "the tiles didn't stop")
    guard.available_ram = lambda: 20000
    guard.answer("use")
    landed(player)
    assert player.parts < 16 and player.playing


def test_tiles_decoding_on_the_processor_stop_the_grid(player, guard):
    guard.opened()
    wait_until(lambda: all(player.hwdec[: player.parts]), 5, "no decoder reported")
    if player.hwdec[0] == "no":
        pytest.skip("no hardware decoding here")
    player.hwdec[3] = "no"
    guard.watch()
    assert guard.question is not None
    assert guard.question.text().startswith("1 of the 16 tiles")
    guard.answer("keep")
    landed(player)
    assert player.parts == 16 and not guard.watching


def test_dropping_frames_pauses_and_asks(player, guard):
    guard.opened()
    player.set_playing(True)
    guard.quiet_until = 0.0
    for _ in range(resources_checks() + 1):
        for counts in player.drop_counts[: player.parts]:
            counts[0] += 30  # 30 frames a tile, at 30 fps, every 0.3 s or so: most of them
        guard.watch()
        wait(0.3)
    assert guard.question is not None and "can't keep up" in guard.question.text()
    assert not player.playing
    guard.answer("keep")
    assert player.playing


def resources_checks():
    from mosaic.guard import SLOW_CHECKS

    return SLOW_CHECKS
